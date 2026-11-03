# Architecture

Lantern is a modular monolith: one FastAPI process serves the API and the built
React UI, and owns a SQLite database under `APP_DATA_DIR`.

```text
Browser ── /api/v1 ──▶ routers ──▶ services ──▶ SQLAlchemy ──▶ SQLite
   ▲                      │            └──────▶ providers ──▶ TMDB, TVmaze
   └── built UI, artwork ─┘            └──────▶ artwork cache (disk)
```

## Boundaries

| Module | Owns | Must not |
|---|---|---|
| `api/v1` | HTTP shape and validation | Hold business rules |
| `services` | Use cases | Know provider wire formats |
| `providers/metadata` | Turning untrusted responses into plain types | Leak raw payloads |
| `providers/resilient.py` | Timeouts, retries, pacing, circuit breaker | Know about any provider |
| `domain` | Pure rules, such as match scoring | Perform I/O |
| `core` | Config, logging, errors, request guards | Import services |

## Decisions

**libtorrent in-process (Phase 2).** libtorrent 2.1.1 ships `manylinux` aarch64
wheels for Python 3.13, so no sidecar is needed. A spike on a Raspberry Pi 5 ran two
real sessions over loopback: 10 mid-file pieces requested through
`set_piece_deadline` arrived hash-verified in 0.92s, with 2.6 MB of a 64 MB file
downloaded. The `TorrentEngine` interface in `CLAUDE.md` still isolates the binding.
The spike hit deprecation warnings on `add_torrent(dict)`, `add_files`, and the
`create_torrent(file_storage)` constructor, so the adapter should use their
replacements.

**Metadata never authorizes media.** Adding a title stores a description only. No
code path leads from a metadata result to a torrent.

**Artwork references, not URLs.** Columns such as `poster_cache_key` hold
`<provider>/<ref>`. Each provider validates a reference against a strict pattern
before mapping it to its own image host, so a client cannot steer the server toward
an arbitrary address. The browser only ever talks to Lantern. Redirects are off, and
files are verified by magic bytes.

**Documentaries.** `is_documentary` is independent of `media_type`, so films
(`documentary`) and documentary series (`series`) are both represented.

**Single title table.** `MediaItem` holds movies and series; `Season` and `Episode`
hang off it. `CLAUDE.md` allows this adaptation of its separate `Series` entity.

**Match correction rebuilds episodes.** It is refused if the series has episode
progress, because that progress would point at deleted rows. The refusal is
deliberate until a safe remapping exists.

**LAN access fails closed.** Enabling it stops startup until authentication exists.
The Docker image binds `0.0.0.0` only inside the container, and Compose publishes it
to the host's loopback.

**Host allow-list.** A loopback server is still reachable by DNS rebinding, so
`HostOriginGuard` checks `Host` on every request and `Origin` on writes and
WebSockets. It is pure ASGI so that it also covers WebSocket scopes.

**TypeScript 6.0, not 7.** `typescript-eslint` 8.72 requires TypeScript below 6.1.

**Migrations at startup.** Single-user, single-process, so `alembic upgrade head`
runs in the lifespan. Take a backup before upgrading (see the README).

**Validate before libtorrent parses.** libtorrent silently rewrites hostile paths, so
`../../x` becomes `name/_/_/x`. That hides an attack rather than refusing it, so
`torrent/parser.py` walks the raw bencoded manifest first, and one bad path rejects
the whole torrent. Metadata from a swarm takes the same path.

**The engine runs on one thread and starts lazily.** libtorrent calls go through a
single-thread executor, so handlers never block. No peer port or DHT traffic exists
until a torrent operation needs one.

**Credentials live beside the database, not in it.** Magnets and `.torrent` files can
hold tracker passkeys. They are written as `0600` files in `torrent-state/`, and
`media_sources.source_reference` holds only the info hash. Magnets are rebuilt from
validated parts, so unknown parameters such as `x.pe` and `ws` never persist, and
trackers on internal addresses are dropped. This keeps credentials out of database
backups rather than encrypting them, because a key stored alongside would add little.

**Catalog rights come from declared metadata.** The Internet Archive adapter accepts
an item only when its `licenseurl` is a Creative Commons license or public-domain
mark. Old-looking items without one are excluded. Redirects may only stay on the
catalog's own hosts.

**Auto-match is deliberately cautious.** It needs a confidence of 0.9 and a 0.1 lead
over the runner-up, so two films sharing a title are left for the user.

**The manifest is a table, not JSON.** `TorrentFile` replaces the specification's
`file_manifest_json`. Only video and subtitle files get rows; others are only counted.

## Known limitations

- Metadata fetched by Inspect has been proven on the local fixture swarm only.
- Removing an inspected magnet's cached folder relies on `delete_data`; Inspect itself
  writes no payload.

- `metadata_cache` entries are never pruned. Growth is slow, but Phase 6 cleanup
  should cover it.
- Rate limiters and job tracking are in-process. That matches the single-process
  design and would need rework for multiple workers.
- SQLite returns naive datetimes, so API timestamps lack a UTC offset.
