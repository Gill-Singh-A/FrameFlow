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
- [ ] Verified against the live TMDB API (needs a key; tested against mocks only)
- [ ] Filename-based matching for imports (Phase 2 needs it; scoring is done)
- [ ] OMDb adapter (optional)

## Later phases: not started

- [ ] Phase 2: torrent ingestion and inspection (library spike passed)
- [ ] Phase 3: range streaming and first playback
- [ ] Phase 4: source switching and robust playback
- [ ] Phase 5: FFmpeg, transcoding, series experience
- [ ] Phase 6: hardening, backup UI, LAN authentication, release

Lantern cannot play media yet. The UI says so and shows no Play control.
