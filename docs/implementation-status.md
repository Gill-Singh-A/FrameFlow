# Implementation status

Checked means implemented and covered by automated tests.

## Phase 0: Foundation

- [x] Backend and frontend scaffolds, with linters, formatters, and type checks
- [x] Configuration validation that fails clearly
- [x] Health endpoints reporting real dependencies
- [x] SQLite schema and Alembic migrations, checked against the models
- [x] Docker image and Compose file, confined to loopback
- [x] CI workflow (written; it has not run on GitHub yet)
- [x] Native development instructions

## Phase 1: Metadata-backed catalog and UI

- [x] Provider interface with TMDB and TVmaze adapters
- [x] Timeouts, bounded retries with jitter, pacing, and a circuit breaker
- [x] Local search cache, with labelled stale results during outages
- [x] Artwork cache that keeps working offline
- [x] Search by title, person (local and TMDB), genre, year, language, external ID
- [x] Add to library, title pages, seasons and episodes
- [x] My List, Recently Added, genre pages
- [x] Manual match correction with scored candidates
- [x] Continue Watching data and display (seeded in tests; no player writes it yet)
- [x] Loading, empty, success, and failure states
- [x] Verified by hand against the live TMDB and TVmaze APIs (automated tests use mocks)
- [ ] OMDb adapter (optional)

## Phase 2: Torrent ingestion and source inspection

- [x] `TorrentEngine` interface and libtorrent adapter on a dedicated thread
- [x] Peer session starts on first use; UPnP and NAT-PMP stay off
- [x] `.torrent` import, parsed offline
- [x] Magnet import, with an explicit metadata-only Inspect
- [x] Rights confirmation stored with its timestamp
- [x] Raw manifest validation: paths, symlinks, size, file count, malformed input
- [x] Only video and subtitle files exposed; file selection persisted
- [x] Tracker credentials kept out of the database, API, and logs
- [x] Filename parsing, match scoring, and cautious auto-match
- [x] Episode mapping by parsed numbers, not torrent order
- [x] Allow-listed catalog registry with an Internet Archive adapter, off by default
- [x] Source trust states enforced before any swarm contact
- [x] Remove source, with cached data deleted only on request
- [x] Real local swarm tests: inspection and selected-file download
- [ ] Metadata exchange seen on a public swarm (a live attempt timed out; local swarm passes)
- [x] Resume data saved when a session stops, and reused on the next play

## Phase 3: Range streaming and first playback

- [x] Seekable reader that waits only for the pieces each read needs
- [x] HTTP range endpoint: GET and HEAD, 206, 416, suffix and open ranges, If-Range
- [x] Bounded responses, backpressure, and cleanup on disconnect
- [x] Tiered piece priorities: read deadlines, near window, forward window, background
- [x] Startup buffer, with the MP4 index located exactly when it trails the media
- [x] Seeks reprioritize at once, without fetching the skipped gap first
- [x] Rebuffering reported and recovered; the player reconnects after a stall
- [x] Opaque, token-protected sessions; idle expiry; restart marks sessions interrupted
- [x] Progress saved atomically, watched at 90%, Continue Watching and Resume
- [x] Stop keeps data by default; delete only by explicit choice; never while reading
- [x] Player: controls, keyboard, speed, full screen, buffering, statistics overlay
- [x] Direct HTTP piece fetching for allow-listed catalogs (see architecture)
- [x] Verified: local swarm playback in Chromium, and a public-domain film from Internet
      Archive (resume mid-film from an empty cache: 59 s; seek to a new spot: 17 s)

## Phase 4: Source switching and robust playback

- [x] Several authorized sources per title, each with its last real playback result
- [x] Source switching at the current moment: the new source buffers while the old one
      plays, the player swaps when it is ready, and a failure leaves the old one playing
- [x] A switch must map to the same title and episode; the old session is stopped after
- [x] Continuity warning when the new source's length or frame rate differs
- [x] Other sources offered when a session cannot start
- [x] Stream discovery with ffprobe: video, audio languages, embedded subtitles
- [x] External `.srt`, `.ass`, `.ssa`, `.vtt` subtitles, converted to WebVTT safely
- [x] Subtitle selection, delay, and size in the player
- [ ] Embedded subtitles and audio-track switching (listed; need Phase 5 conversion)
- [ ] Switching tested on two real public swarms of the same film (tested locally and
      in Chromium against two web-seeded torrents)

## Later phases: not started

- [ ] Phase 5: FFmpeg, transcoding, series experience
- [ ] Phase 6: hardening, backup UI, LAN authentication, release

Formats the browser cannot play directly are refused with an explanation until
transcoding arrives in Phase 5.
