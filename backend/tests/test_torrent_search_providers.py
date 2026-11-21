"""The two indexers that answer with markup rather than JSON.

The fixtures copy the shape of the real pages, including the parts that make them
awkward: a namespaced RSS feed, a results table whose size cell holds a nested
span, and an info hash that lives on a different page from the result.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from app.core.config import Settings
from app.providers.resilient import (
    FORBIDDEN_AUTOMATION,
    CircuitBreaker,
    ProviderError,
    ResilientClient,
)
from app.providers.torrent_search.nyaa import NyaaProvider
from app.providers.torrent_search.registry import build_torrent_search_providers
from app.providers.torrent_search.scrape import (
    find_info_hash,
    parse_size,
    read_feed_items,
    read_result_rows,
)
from app.providers.torrent_search.x1337 import X1337Provider

Handler = Callable[[httpx.Request], httpx.Response]


def _provider_client(handler: Handler, provider_id: str = "fake") -> ResilientClient:
    async def no_sleep(_: float) -> None:
        return None

    return ResilientClient(
        provider_id,
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        timeout_seconds=1,
        requests_per_second=1000,
        breaker=CircuitBreaker(threshold=3),
        sleep=no_sleep,
        forbidden_message=FORBIDDEN_AUTOMATION,
    )


NYAA_FEED = """<?xml version="1.0" encoding="utf-8"?>
<rss xmlns:nyaa="https://nyaa.si/xmlns/nyaa" version="2.0">
 <channel>
  <title>Nyaa - "sintel" - Torrent File RSS</title>
  <item>
   <title>Sintel.2010.1080p.BluRay.x264 &#38; extras</title>
   <nyaa:seeders>47</nyaa:seeders>
   <nyaa:leechers>4</nyaa:leechers>
   <nyaa:infoHash>24CE4F046AEB05659105C9784142139E3F45D487</nyaa:infoHash>
   <nyaa:categoryId>1_2</nyaa:categoryId>
   <nyaa:category>Anime - English-translated</nyaa:category>
   <nyaa:size>9.1 GiB</nyaa:size>
   <description><![CDATA[<a href="https://nyaa.si/view/1">#1</a> | 9.1 GiB]]></description>
  </item>
  <item>
   <title>Sintel Soundtrack FLAC</title>
   <nyaa:seeders>9</nyaa:seeders>
   <nyaa:leechers>1</nyaa:leechers>
   <nyaa:infoHash>aabbccddeeff00112233445566778899aabbccdd</nyaa:infoHash>
   <nyaa:categoryId>2_2</nyaa:categoryId>
   <nyaa:category>Audio - Lossless</nyaa:category>
   <nyaa:size>412.3 MiB</nyaa:size>
  </item>
  <item>
   <title>Sintel Live Action Remake</title>
   <nyaa:seeders>3</nyaa:seeders>
   <nyaa:leechers>0</nyaa:leechers>
   <nyaa:infoHash>not-a-hash</nyaa:infoHash>
   <nyaa:categoryId>4_2</nyaa:categoryId>
   <nyaa:size>1.2 GiB</nyaa:size>
  </item>
 </channel>
</rss>
"""


async def test_nyaa_reads_a_namespaced_feed_and_keeps_only_playable_results() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, text=NYAA_FEED)

    results = await NyaaProvider("https://nyaa.test/", _provider_client(handler)).search("sintel")

    # The audio item is not video, and the third item's hash is not a hash.
    assert len(results) == 1
    only = results[0]
    assert only.name == "Sintel.2010.1080p.BluRay.x264 & extras"  # the entity was decoded
    assert only.info_hash == "24ce4f046aeb05659105c9784142139e3f45d487"
    assert only.size_bytes == parse_size("9.1 GiB")
    assert (only.seeders, only.leechers) == (47, 4)
    assert only.category == "Anime - English-translated"
    assert only.info_hash in only.magnet_uri

    assert requests[0].url.params["q"] == "sintel"
    assert requests[0].url.params["page"] == "rss"


async def test_nyaa_asks_for_every_category_regardless_of_media_type() -> None:
    """An anime film and an anime series share a category, so neither narrows it."""
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params["c"])
        return httpx.Response(200, text=NYAA_FEED)

    provider = NyaaProvider("https://nyaa.test", _provider_client(handler))
    for category in ("movie", "series", None):
        assert len(await provider.search("sintel", category=category)) == 1
    assert asked == ["0_0", "0_0", "0_0"]


X1337_SEARCH = """<html><body>
<table class="table-list table-responsive table-striped">
<thead><tr><th class="coll-1 name">Name</th><th class="coll-2 seeds">SE</th></tr></thead>
<tbody>
<tr>
 <td class="coll-1 name"><a href="/sub/54/0/" class="icon"><i class="flaticon-tv"></i></a><a
   href="/torrent/1234567/Sintel-2010-1080p/">Sintel 2010 1080p BluRay x264</a></td>
 <td class="coll-2 seeds">1,204</td>
 <td class="coll-3 leeches">87</td>
 <td class="coll-date">Mar. 1st &#39;24</td>
 <td class="coll-4 size mob-vip">1.4 GB<span class="seeds">1,204</span></td>
 <td class="coll-5 uploader"><a href="/user/someone/">someone</a></td>
</tr>
<tr>
 <td class="coll-1 name"><a href="/torrent/7654321/Sintel-720p/">Sintel 720p WEB</a></td>
 <td class="coll-2 seeds">12</td>
 <td class="coll-3 leeches">0</td>
 <td class="coll-4 size mob-vip">512.5 MB<span class="seeds">12</span></td>
</tr>
<tr>
 <td class="coll-1 name"><a href="/ad/promo/">Sponsored listing</a></td>
 <td class="coll-2 seeds">lots</td>
</tr>
</tbody></table></body></html>
"""

_DETAILS = {
    "/torrent/1234567/Sintel-2010-1080p/": (
        '<a href="magnet:?xt=urn:btih:1111111111111111111111111111111111111111&amp;dn=a">Magnet</a>'
    ),
    "/torrent/7654321/Sintel-720p/": (
        "<div><strong>Infohash</strong><span>2222222222222222222222222222222222222222</span></div>"
    ),
}


def _x1337_handler(requests: list[str]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        # The raw path is what went on the wire; `.path` is a decoded view of it.
        requests.append(request.url.raw_path.decode())
        detail = _DETAILS.get(request.url.path)
        if detail is not None:
            return httpx.Response(200, text=detail)
        return httpx.Response(200, text=X1337_SEARCH)

    return handler


async def test_1337x_reads_the_table_then_fetches_each_hash_from_its_own_page() -> None:
    requests: list[str] = []
    provider = X1337Provider(
        "https://1337x.test", _provider_client(_x1337_handler(requests)), detail_limit=10
    )

    results = await provider.search("sintel")

    assert [r.name for r in results] == ["Sintel 2010 1080p BluRay x264", "Sintel 720p WEB"]
    # A magnet link on one page, a labelled hash on the other.
    assert [r.info_hash for r in results] == ["1" * 40, "2" * 40]
    # The nested span in the size cell must not run into the size.
    assert [r.size_bytes for r in results] == [parse_size("1.4 GB"), parse_size("512.5 MB")]
    assert [r.seeders for r in results] == [1204, 12]
    assert requests[0] == "/search/sintel/1/"
    assert sorted(requests[1:]) == sorted(_DETAILS)


async def test_1337x_follows_only_the_best_seeded_rows_up_to_the_limit() -> None:
    requests: list[str] = []
    provider = X1337Provider(
        "https://1337x.test", _provider_client(_x1337_handler(requests)), detail_limit=1
    )

    results = await provider.search("sintel")

    assert [r.seeders for r in results] == [1204]
    assert requests == ["/search/sintel/1/", "/torrent/1234567/Sintel-2010-1080p/"]


async def test_1337x_narrows_the_path_by_media_type() -> None:
    requests: list[str] = []
    provider = X1337Provider(
        "https://1337x.test", _provider_client(_x1337_handler(requests)), detail_limit=1
    )

    await provider.search("sintel", category="movie")
    await provider.search("sintel", category="series")

    assert requests[0] == "/category-search/sintel/Movies/1/"
    assert [r for r in requests if r.startswith("/category-search")][1] == (
        "/category-search/sintel/TV/1/"
    )


async def test_1337x_keeps_a_query_inside_its_own_path_segment() -> None:
    """The query lands in a URL path, so it must not be able to steer the path."""
    requests: list[str] = []
    provider = X1337Provider(
        "https://1337x.test", _provider_client(_x1337_handler(requests)), detail_limit=1
    )

    await provider.search("../../admin?x=1 & y")

    assert requests[0] == "/search/%2E%2E%2F%2E%2E%2Fadmin%3Fx%3D1%20%26%20y/1/"
    # Nothing survived that a server would read as a path step or a query.
    assert "/../" not in requests[0] and "?" not in requests[0]


async def test_1337x_says_unavailable_rather_than_empty_when_details_are_refused() -> None:
    """A blocked indexer and an indexer with nothing to offer are not the same."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/torrent/"):
            return httpx.Response(403, text="Just a moment...")
        return httpx.Response(200, text=X1337_SEARCH)

    provider = X1337Provider("https://1337x.test", _provider_client(handler), detail_limit=10)

    with pytest.raises(ProviderError) as caught:
        await provider.search("sintel")
    assert caught.value.kind == "unavailable"


async def test_1337x_reports_a_refused_search_as_a_blocked_client_not_a_bad_key() -> None:
    provider = X1337Provider(
        "https://1337x.test",
        _provider_client(lambda _: httpx.Response(403, text="Just a moment...")),
        detail_limit=10,
    )

    with pytest.raises(ProviderError) as caught:
        await provider.search("sintel")
    assert caught.value.message == FORBIDDEN_AUTOMATION
    assert "credential" not in caught.value.message


async def test_an_empty_table_is_no_results_and_no_error() -> None:
    provider = X1337Provider(
        "https://1337x.test",
        _provider_client(lambda _: httpx.Response(200, text="<html><body>no hits</body></html>")),
        detail_limit=10,
    )
    assert await provider.search("nothing at all") == []


# --- the readers themselves ----------------------------------------------------


def test_a_truncated_feed_drops_only_its_unfinished_item() -> None:
    cut = NYAA_FEED[: NYAA_FEED.index("<nyaa:categoryId>2_2")]
    items = read_feed_items(cut, "item", frozenset({"title", "nyaa:infohash"}))
    assert [item["title"] for item in items] == ["Sintel.2010.1080p.BluRay.x264 & extras"]


def test_a_feed_cannot_expand_entities_against_the_reader() -> None:
    """`html.parser` reports entity declarations; it never expands them."""
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE rss ['
        '<!ENTITY a "boom">'
        + "".join(f'<!ENTITY e{n} "&e{n - 1};&e{n - 1};">' for n in range(1, 8))
    ) + "]><rss><item><title>&e7;</title></item></rss>"
    items = read_feed_items(bomb, "item", frozenset({"title"}))
    assert items == [{"title": "&e7;"}]


def test_rows_without_a_link_a_name_or_peer_counts_are_dropped() -> None:
    rows = read_result_rows(X1337_SEARCH, "/torrent/")
    assert [row.path for row in rows] == [
        "/torrent/1234567/Sintel-2010-1080p/",
        "/torrent/7654321/Sintel-720p/",
    ]


def test_sizes_are_read_in_powers_of_1024_whichever_way_the_unit_is_spelt() -> None:
    assert parse_size("1 GiB") == parse_size("1 GB") == 1024**3
    assert parse_size("1,024 KiB") == 1024**2
    assert parse_size("512.5 MB") == int(512.5 * 1024**2)
    assert [parse_size(text) for text in ("", "N/A", "0 B", "-4 GB", None)] == [None] * 5


def test_a_page_with_no_hash_yields_none_rather_than_a_guess() -> None:
    assert find_info_hash("<html>deadbeef</html>") is None
    assert find_info_hash("urn:btih:" + "AB" * 20) == "ab" * 20


def test_both_markup_indexers_are_off_until_configured(
    make_settings: Callable[..., Settings],
) -> None:
    def ids(**overrides: object) -> list[str]:
        built = build_torrent_search_providers(make_settings(**overrides), httpx.AsyncClient())
        return [provider.provider_id for provider in built]

    assert ids() == []
    assert ids(torrent_search_nyaa_enabled=True) == ["nyaa"]
    assert ids(torrent_search_nyaa_enabled=True, torrent_search_1337x_enabled=True) == [
        "nyaa",
        "1337x",
    ]
