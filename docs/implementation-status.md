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
- [ ] Resume data for active downloads (Phase 3, when downloads exist)

## Later phases: not started

- [ ] Phase 3: range streaming and first playback
- [ ] Phase 4: source switching and robust playback
- [ ] Phase 5: FFmpeg, transcoding, series experience
- [ ] Phase 6: hardening, backup UI, LAN authentication, release

Lantern cannot play media yet. The UI says so and shows no Play control. Nothing in
the API downloads media; only the engine tests do, against a local fixture swarm.
