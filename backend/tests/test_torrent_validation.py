from __future__ import annotations

import base64
from pathlib import Path

import pytest

from app.torrent.parser import parse_torrent
from app.torrent.validation import (
    TorrentLimits,
    TorrentValidationError,
    media_kind,
    parse_magnet,
    safe_relative_path,
)
from tests.torrent_fixtures import build_fixture, craft_torrent, multi_file_info

HASH = "a" * 40
LIMITS = TorrentLimits(
    max_metadata_bytes=1024 * 1024,
    max_files=100,
    max_total_bytes=10**12,
    max_path_length=512,
)


@pytest.mark.parametrize(
    "components",
    [
        [],
        ["..", "evil.mp4"],
        ["a", "..", "b"],
        ["."],
        [""],
        ["a/b.mp4"],
        ["a\\b.mp4"],
        ["C:", "x.mp4"],
        ["x.mp4:stream"],
        ["CON.mp4"],
        ["nul"],
        ["lpt1.txt"],
        ["trailing."],
        ["trailing "],
        ["nul\x00byte.mp4"],
        ["ctl\x1b[31m.mp4"],
        ["rtl\u202eevil.mp4"],
        ["x" * 300],
    ],
)
def test_unsafe_paths_are_rejected(components: list[str]) -> None:
    with pytest.raises(TorrentValidationError) as caught:
        safe_relative_path(components, max_length=4096)
    assert caught.value.code == "unsafe_torrent_path"


def test_overlong_total_path_is_rejected() -> None:
    with pytest.raises(TorrentValidationError):
        safe_relative_path(["a" * 100] * 10, max_length=512)


def test_safe_path_keeps_unicode() -> None:
    assert safe_relative_path(["Amélie", "映画.mkv"], max_length=512) == "Amélie/映画.mkv"


@pytest.mark.parametrize(
    ("path", "kind"),
    [("a.MKV", "video"), ("a.srt", "subtitle"), ("a.exe", "other"), ("a.mp4.exe", "other")],
)
def test_media_kind(path: str, kind: str) -> None:
    assert media_kind(path) == kind


def test_magnet_hex_is_normalized() -> None:
    parsed = parse_magnet(f"magnet:?xt=urn:btih:{'A' * 40}&dn=Hello%20World")
    assert parsed.info_hash == HASH
    assert parsed.display_name == "Hello World"


def test_magnet_base32_is_converted() -> None:
    digest = bytes.fromhex(HASH)
    assert (
        parse_magnet(f"magnet:?xt=urn:btih:{base64.b32encode(digest).decode()}").info_hash == HASH
    )


def test_magnet_v2() -> None:
    parsed = parse_magnet(f"magnet:?xt=urn:btmh:1220{'b' * 64}")
    assert (parsed.info_hash, parsed.is_v2) == ("b" * 64, True)


@pytest.mark.parametrize(
    "uri",
    [
        "",
        "http://example.com/a.torrent",
        "magnet:?dn=nohash",
        "magnet:?xt=urn:btih:short",
        f"magnet:?xt=urn:sha1:{HASH}",
        f"magnet:?xt=urn:btih:{'z' * 40}",
        f"magnet:?xt=urn:btmh:1114{'b' * 64}",
        f"magnet:?xt=urn:btih:{HASH}&" + "tr=x&" * 3000,
        "javascript:alert(1)",
    ],
)
def test_malformed_magnets_are_rejected(uri: str) -> None:
    with pytest.raises(TorrentValidationError) as caught:
        parse_magnet(uri)
    assert caught.value.code == "invalid_magnet"
    assert "alert" not in caught.value.message


def test_magnet_drops_unknown_params_and_internal_trackers() -> None:
    parsed = parse_magnet(
        f"magnet:?xt=urn:btih:{HASH}&x.pe=10.0.0.1:1&ws=http://10.0.0.1/"
        "&tr=https://tracker.example/announce"
        "&tr=http://127.0.0.1:9000/announce&tr=http://localhost/a&tr=udp://192.168.1.1:80"
        "&tr=http://169.254.169.254/latest&tr=file:///etc/passwd&tr=http://[::1]/a"
    )
    assert parsed.trackers == ("https://tracker.example/announce",)
    uri = parsed.canonical_uri()
    assert "x.pe" not in uri
    assert "ws=" not in uri
    assert "127.0.0.1" not in uri


def test_canonical_magnet_round_trips() -> None:
    first = parse_magnet(f"magnet:?xt=urn:btih:{HASH}&dn=A%26B&tr=https://t.example/a%3Fkey%3D1")
    assert parse_magnet(first.canonical_uri()) == first


def test_valid_torrent_exposes_only_media(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    parsed = parse_torrent(fixture.torrent, LIMITS)
    assert parsed.info_hash == fixture.info_hash
    assert parsed.file_count == 5
    assert parsed.hidden_file_count == 2
    assert {(f.path.rsplit("/")[-1], f.media_kind) for f in parsed.files} == {
        ("Test.Pack.2019.1080p.mkv", "video"),
        ("bonus.mp4", "video"),
        ("subs.srt", "subtitle"),
    }


@pytest.mark.parametrize(
    "paths",
    [
        [[b"..", b"..", b"evil.mp4"]],
        [[b"/etc", b"passwd"]],
        [[b"a", b"..", b"..", b"..", b"x.mkv"]],
        [[b"C:\\Windows\\x.exe"]],
        [[b"NUL.mp4"]],
        [[b"a\x00b.mp4"]],
    ],
)
def test_hostile_manifest_paths_reject_the_whole_torrent(paths: list[list[bytes]]) -> None:
    with pytest.raises(TorrentValidationError) as caught:
        parse_torrent(craft_torrent(multi_file_info([[b"ok.mp4"], *paths])), LIMITS)
    assert caught.value.code == "unsafe_torrent_path"


def test_hostile_single_file_name_is_rejected() -> None:
    info = {b"name": b"../evil.mp4", b"piece length": 16384, b"pieces": b"a" * 20, b"length": 10}
    with pytest.raises(TorrentValidationError):
        parse_torrent(craft_torrent(info), LIMITS)


def test_hostile_utf8_path_alternative_is_checked() -> None:
    info = multi_file_info([[b"ok.mp4"]])
    info[b"files"][0][b"path.utf-8"] = [b"..", b"evil.mp4"]
    with pytest.raises(TorrentValidationError):
        parse_torrent(craft_torrent(info), LIMITS)


def test_hostile_v2_file_tree_is_rejected() -> None:
    leaf = {b"": {b"length": 10, b"pieces root": b"a" * 32}}
    info = {
        b"name": b"pack",
        b"piece length": 16384,
        b"meta version": 2,
        b"file tree": {b"..": {b"evil.mp4": leaf}},
    }
    with pytest.raises(TorrentValidationError) as caught:
        parse_torrent(craft_torrent(info), LIMITS)
    assert caught.value.code == "unsafe_torrent_path"


def test_symlink_attribute_is_rejected() -> None:
    info = multi_file_info([[b"ok.mp4"]])
    info[b"files"][0] |= {b"attr": b"l", b"symlink path": [b"..", b"..", b"etc", b"passwd"]}
    with pytest.raises(TorrentValidationError):
        parse_torrent(craft_torrent(info), LIMITS)


@pytest.mark.parametrize(
    "data",
    [b"", b"not bencoded", b"de", b"d4:infoi1ee", b"d4:infodee", b"l" * 5000, b"i1e"],
)
def test_malformed_torrents_are_rejected(data: bytes) -> None:
    with pytest.raises(TorrentValidationError) as caught:
        parse_torrent(data, LIMITS)
    assert caught.value.code == "invalid_torrent"


def test_oversized_metadata_is_rejected_before_decoding() -> None:
    with pytest.raises(TorrentValidationError) as caught:
        parse_torrent(b"x" * (LIMITS.max_metadata_bytes + 1), LIMITS)
    assert caught.value.code == "torrent_too_large"


def test_file_count_limit() -> None:
    paths = [[f"f{i}.mp4".encode()] for i in range(101)]
    with pytest.raises(TorrentValidationError) as caught:
        parse_torrent(craft_torrent(multi_file_info(paths)), LIMITS)
    assert caught.value.code == "torrent_too_many_files"


def test_total_size_limit() -> None:
    small = TorrentLimits(1024 * 1024, 100, max_total_bytes=5, max_path_length=512)
    with pytest.raises(TorrentValidationError) as caught:
        parse_torrent(craft_torrent(multi_file_info([[b"a.mp4"]])), small)
    assert caught.value.code == "torrent_too_big"


def test_torrent_with_no_media_is_valid_but_exposes_nothing() -> None:
    parsed = parse_torrent(craft_torrent(multi_file_info([[b"a.txt"], [b"b.zip"]])), LIMITS)
    assert parsed.files == ()
    assert parsed.hidden_file_count == 2
