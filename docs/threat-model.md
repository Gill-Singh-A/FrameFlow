# Threat model

FrameFlow runs on a home machine and handles untrusted input: torrent manifests,
magnet links, subtitles, media files, provider responses, and, with LAN access on,
requests from other devices. This page lists what could go wrong, what stops it, and
which test shows that it does. Test paths are under `backend/tests/` unless noted.

## Who and what is untrusted

| Source | Trusted? |
|---|---|
| The person at the server's own browser | Yes (loopback, native runs) |
| A paired LAN device | Yes, as much as the server's own browser |
| Any other LAN device, or a web page in any browser | No |
| Torrent manifests, magnet links, file names, file contents, subtitles | No |
| Metadata providers, catalogs, web seeds, DNS answers | No; answers are validated |
| Peers in a swarm | No; pieces are hash-checked by libtorrent and the web-seed fetcher |

## Network exposure

| Threat | Defence | Tests |
|---|---|---|
| Reached from the LAN or internet without consent | Binds 127.0.0.1; other addresses refused unless `ENABLE_LAN_ACCESS`; Compose publishes to loopback | `test_config.py` (bind and LAN rules) |
| LAN device uses FrameFlow without permission | Every API request from another machine needs a paired-device cookie; pairing codes are single-use, expire in 10 minutes, rate-limited per address and overall, and voided after 10 wrong guesses | `test_lan_auth.py`, `frontend/e2e/pairing.spec.ts` |
| Stolen database lets someone sign in | Only SHA-256 hashes of device tokens and codes are stored | `test_lan_auth.py::test_pairing_issues_a_cookie_that_works_until_revoked` |
| Forged or oversized device cookie | Unknown tokens refused; tokens over 128 characters rejected before lookup | `test_lan_auth.py::test_a_forged_or_tampered_cookie_is_refused` |
| Script on the page steals the cookie | `HttpOnly`; `SameSite=Strict`; `Secure` over HTTPS | `test_lan_auth.py`, `pairing.spec.ts` (`document.cookie`) |
| DNS rebinding | Host allow-list; on a LAN only IP-literal Hosts are added (rebinding needs a name) | `test_platform.py::test_foreign_host_is_rejected`, `test_lan_auth.py::test_lan_hosts_and_origins` |
| Cross-site writes (CSRF) | Origin on writes must be a listed host or the request's own host; cookie is `SameSite=Strict` | `test_platform.py::test_cross_origin_write_is_rejected`, `test_lan_auth.py::test_lan_hosts_and_origins` |
| Torrent engine controlled from the network | No control interface is exposed; the peer port carries only BitTorrent | (design) |
| FFmpeg's input server reached by others | Gateway listens on 127.0.0.1 only, under a random 192-bit path per session | `test_threat_model.py::test_gateway_listens_on_loopback_and_resists_abuse` |

## Hostile torrents and paths

| Threat | Defence | Tests |
|---|---|---|
| Path traversal, absolute paths, device names, alternate separators | Raw bencode validated before libtorrent sees it (libtorrent silently rewrites `../`) | `test_torrent_validation.py::test_unsafe_paths_are_rejected`, `test_hostile_manifest_paths_reject_the_whole_torrent` |
| Symlinks in a torrent | Symlink attribute rejects the torrent | `test_symlink_attribute_is_rejected` |
| Oversized manifest, too many files, absurd total size | Limits checked before decoding | `test_oversized_metadata_is_rejected_before_decoding`, `test_file_count_limit`, `test_total_size_limit` |
| Malformed magnets, internal trackers | Strict parser; magnets rebuilt from validated parts | `test_malformed_magnets_are_rejected`, `test_magnet_drops_unknown_params_and_internal_trackers` |
| A source ID escapes the cache directory | IDs resolved and checked against the cache root | `test_sources_api.py::test_source_id_cannot_escape_cache` |
| Tracker passkeys leak | Kept in 0600 files, never in the database, API, or logs | `test_tracker_credentials_stay_out_of_api_and_database` |
| Unauthorized source started automatically | Only `authorized_catalog` and `user_supplied` sources contact a swarm | `test_unverified_source_never_reaches_the_engine` |

## Media processing

| Threat | Defence | Tests |
|---|---|---|
| FFmpeg argument injection | Argument arrays only; no torrent value reaches a command line; ffprobe gets `file:<path>` with `-protocol_whitelist file` | `test_threat_model.py::test_probe_cannot_be_fed_options_through_a_file_name`, `test_hls_units.py::test_ffmpeg_arguments_allow_only_loopback_http_input` |
| A "subtitle" that is a playlist makes FFmpeg fetch URLs (SSRF) | Input format forced; only `pipe` allowed | `test_tracks.py::test_a_playlist_disguised_as_subtitles_fetches_nothing` |
| Malformed or huge subtitles | 5 MB limit; encoding fallbacks; output must be WebVTT | `test_tracks.py::test_bad_subtitles_are_refused`, `test_binary_junk_yields_no_cues` |
| Subtitle markup runs as script | WebVTT cues are rendered as text by the browser; tags are not HTML | `test_tracks.py::test_srt_becomes_webvtt_without_markup_that_can_run` |
| Injected timing lines in extracted cues | Payload lines containing `-->` are dropped | `test_hls_units.py::test_merging_cues_removes_overlap_and_unsafe_lines` |
| Hostile ffprobe output | Parsed defensively, size-capped, time-limited | `test_tracks.py::test_parse_probe_tolerates_hostile_output` |
| Segment names used for traversal | Names must match `g<n>-<5 digits>.ts`; generation and index checked | `test_transcoding.py::test_segment_names_and_tokens_are_strict` |

## Sessions and streaming

| Threat | Defence | Tests |
|---|---|---|
| Guessing another session's ID | 256-bit token per session; wrong token and unknown ID give the same 404 | `test_playback.py::test_unknown_or_wrong_token_is_indistinguishable` |
| Invalid byte ranges | RFC 9110 parsing, 416 for unsatisfiable ranges, responses capped at 8 MiB | `test_playback_units.py::test_parse_range`, `test_unsatisfiable_ranges`, `test_playback.py::test_range_semantics` |
| Reading files outside the session | The reader exposes no path; only the selected file of the session's torrent | (design), `test_playback.py` |

## Outbound requests (SSRF)

| Threat | Defence | Tests |
|---|---|---|
| Artwork refs or catalog redirects reach internal hosts | Per-provider image refs; catalog and web-seed redirects stay on allow-listed hosts | `test_webseed.py::test_fetch_refuses_redirects_off_the_allow_list`, `test_sources_api.py::test_catalog_redirect_stays_on_catalog_hosts` |
| A DNS-over-HTTPS answer points at the LAN or cloud metadata | Only public unicast addresses are used; TLS still verifies the real hostname | `test_resolver.py::test_parse_answer_keeps_public_addresses_of_the_asked_type` |

## Resource exhaustion

| Threat | Defence | Tests |
|---|---|---|
| Too many playback sessions or conversions | Configurable limits (2 and 1 by default) | `test_playback.py::test_session_limit`, `test_transcoding.py::test_conversion_limit` |
| Disk filled by downloads | Cache limit with least-recently-played eviction; nothing in use is touched | `test_operations.py::test_cache_limit_evicts_oldest_inactive_first` |
| Disk filled by conversion | Per-session segment cap; segments deleted with the session and at startup | `test_transcoding.py::test_stopping_kills_conversion_and_removes_segments`, `test_threat_model.py::test_restart_discards_conversion_leftovers_and_keeps_downloads` |
| Runaway FFmpeg | Paused when far ahead, killed on stop, `nice`, its own process group | `test_transcoding.py` |
| Oversized uploads and request floods | Upload size limit; rate limits on import, search, and pairing | `test_sources_api.py::test_oversized_upload_is_stopped`, `test_lan_auth.py::test_expired_codes_and_guessing_fail` |
| Leaks in long sessions | Readers and streams released on stop | `test_playback.py::test_long_session_with_many_seeks_leaks_nothing` |
| Gateway header floods | 8 KiB header limit, 10 s header timeout | `test_threat_model.py::test_gateway_listens_on_loopback_and_resists_abuse` |

## Data handling

| Threat | Defence | Tests |
|---|---|---|
| Keys or credentials in logs or diagnostics | Redaction by key name and value pattern; diagnostics store only safe fields | `test_platform.py::test_redaction`, `test_operations.py::test_diagnostics_report_and_export_hold_no_secrets`, `test_recent_problems_are_listed_without_secrets` |
| A hostile backup archive on restore | Members whitelisted; no links, absolute paths, or `..`; integrity and schema checked; current data moved aside | `test_operations.py::test_restore_refuses_hostile_or_broken_archives`, `test_restore_refuses_a_backup_from_a_newer_schema` |
| Restore while running corrupts data | Restore needs the data-directory lock the server holds | `test_operations.py::test_restore_round_trip_moves_current_data_aside` |
| Two servers on one data directory | The same lock refuses the second | `test_operations.py::test_second_server_on_the_same_data_refuses_to_start` |
| Destructive defaults | Stop keeps data; removing a source keeps data unless asked; clearing asks first | `test_playback.py::test_stop_keeps_cache_and_resume_data_by_default`, `test_sources_api.py::test_remove_keeps_cached_data_unless_asked` |

## Content boundary

| Threat | Defence | Tests |
|---|---|---|
| An unlicensed index is added | The catalog registry is an allow-list; the code is scanned for known index names | `test_sources_api.py::test_catalog_allow_list_has_no_unreviewed_adapters`, `test_threat_model.py::test_no_unlicensed_index_appears_in_the_code` |

## Accepted risks

- **Plain HTTP on a LAN.** Anyone who can watch your network traffic can copy a
  device cookie. Use a trusted network, or a TLS reverse proxy.
- **Paired devices are fully trusted**, including pairing and unpairing others. That
  matches a single-household design; there are no per-user roles.
- **The DoH resolver** (Cloudflare or Google by default) learns which provider
  hostnames FrameFlow looks up. `METADATA_DNS=system` avoids that.
- **Backups contain tracker credentials and watch history.** They are written 0600,
  and the UI and command say to keep them private.
