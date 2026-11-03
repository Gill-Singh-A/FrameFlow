# Lantern

A self-hosted, local-first streaming app with a Netflix-style interface. The project
codename is FrameFlow; `CLAUDE.md` is the specification.

**Current state:** you can search metadata, build a library, add authorized torrent
sources, and **play them while they download**, with seeking, pausing, resume,
switching between sources mid-film, and subtitles from the torrent. Files the
browser can play directly work; transcoding is not built yet. See
[implementation status](docs/implementation-status.md).

Lantern is for public-domain, openly licensed, and otherwise authorized content. It
contains no integration with unlicensed torrent indexes.

## Run with Docker

```bash
cp .env.example .env      # optional: add TMDB_API_KEY for movies
docker compose up -d --build
```

Open <http://localhost:8096>. Only the host's loopback can reach the web port.

## Run natively

Needs Python 3.13, [uv](https://docs.astral.sh/uv/), Node 26, and FFmpeg (optional
until playback exists). Run `chmod 600 .env` to keep your key private to your account.

```bash
cp .env.example .env      # backend/.env also works, and overrides this one
./scripts/dev.sh
```

Open <http://localhost:5173>. The API runs on port 8096, with docs at `/api/docs`.
`./scripts/healthcheck.sh` prints readiness.

To serve the built UI from the API on a single port:

```bash
cd frontend && npm ci && npm run build && cd ../backend
FRONTEND_DIST=../frontend/dist uv run uvicorn app.asgi:app --port 8096
```

## Metadata providers

| Provider | Covers | Setup |
|---|---|---|
| TVmaze | Series | None. Data is CC BY-SA 4.0, and Lantern shows the attribution. |
| TMDB | Movies, series | Free key from themoviedb.org, in `TMDB_API_KEY`. |

Without a TMDB key, search still works for series and tells you what is missing.

## Sources

Open **Settings → Manage sources**, or use **Add source** on a title.

- **Torrent file:** parsed on your machine, with no network contact.
- **Magnet link:** stored after validation. **Inspect** then asks peers for the file
  list. It downloads no media, and it leaves the swarm as soon as it has the list.
- **Open catalogs:** set `CATALOG_INTERNET_ARCHIVE_ENABLED=true` to search Internet
  Archive items that declare a Creative Commons license or public-domain mark.

Adding your own source requires confirming that you are authorized. Lantern records
that locally but cannot verify it, and it never labels a source as legal. `.torrent`
files and magnet links can contain tracker passkeys, so they live in private files
under `torrent-state/` and not in the database.

The peer port stays closed until the first torrent operation. Lantern never configures
router port forwarding (UPnP and NAT-PMP are off), so to accept incoming peers you
must allow `TORRENT_LISTEN_PORT` on TCP and UDP yourself.

## Playback

Press **Play** on a title with a ready source. Lantern starts the torrent, fetches the
first seconds and the file's header, and starts the video when the startup buffer is
full. It then keeps the next stretch of video urgent while the rest downloads at low
priority. Seeking jumps straight to the new position.

- **What plays:** MP4 and WebM in every mainstream browser; MKV, MOV, and OGV where
  the browser supports them. AVI, TS, and MPEG need conversion, which isn't available.
- **Start time** depends on the swarm. A file needs to arrive at least as fast as its
  bitrate: a 4 Mbit/s film needs about 0.5 MB/s. Lantern shows peers and speed while
  it waits, and explains when nothing arrives.
- **Stopping:** Back keeps downloaded data so you can resume quickly. The trash icon in
  the player stops and deletes this title's downloaded data.
- **Switching sources:** the layers icon lists other sources for the same title or
  episode, with how their last playback went. The current source keeps playing while
  the new one buffers at the same moment, then the player swaps. If the new one fails,
  nothing is interrupted. Different releases can start at slightly different points,
  and the player says so when their lengths differ.
- **Subtitles:** the captions icon lists `.srt`, `.ass`, `.ssa`, and `.vtt` files from
  the torrent, with delay and size controls. Subtitles inside the video file and
  choosing another audio track are listed, but need conversion (Phase 5).
- **Statistics:** the gauge icon shows buffer, speed, peers, and file. It is off by
  default. Keys: Space or K play/pause, arrows seek and change volume, M mute,
  F full screen.

## Tests

```bash
cd backend
uv run ruff format --check . && uv run ruff check . && uv run mypy && uv run pytest

cd ../frontend
npm run format:check && npm run lint && npm run typecheck && npm test
npm run build && npm run test:e2e
```

On ARM Linux, add `PLAYWRIGHT_CHROMIUM_PATH=/usr/bin/chromium` to the last command.
Playwright uses a local provider stub and a throwaway database.

## Data, backup, and restore

Everything lives under `APP_DATA_DIR` (`backend/data` natively, the `lantern-data`
volume in Docker). In `app.db`, the library, My List, progress, and settings are
worth keeping, and so is `torrent-state/`, which holds your imported sources.
`artwork/` and `media-cache/` are caches and can be fetched again.

Back up with SQLite's own mechanism rather than copying a live file:

```bash
sqlite3 backend/data/app.db ".backup 'lantern-backup.db'"
```

To restore, stop Lantern and replace `app.db` with the backup. Delete any `app.db-wal`
and `app.db-shm` files beside it first.

## Upgrading

Back up, then pull and rebuild. Migrations run automatically at startup.

## Security

- Binds to `127.0.0.1`. Other addresses are refused, and LAN access stays disabled
  until authentication exists.
- `Host` and `Origin` checks guard against DNS rebinding and cross-site writes.
- API keys stay on the server and are redacted from logs.
- No analytics or telemetry. The browser only talks to Lantern, which fetches
  metadata and artwork itself.

More: [architecture](docs/architecture.md), [API](docs/api.md),
[troubleshooting](docs/troubleshooting.md).
