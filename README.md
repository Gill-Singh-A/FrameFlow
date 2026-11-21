# FrameFlow

A self-hosted, local-first streaming app with a Netflix-style interface.

**Version 1.2.0.** Search metadata, build a library, **auto-source torrents** on add,
and **play them while they download**: seeking, resume, buffer visualization,
switching sources mid-film, subtitles, conversion of formats the browser can't play,
and series with Next Episode. **Download sources ahead of time** for smooth playback.
Optional LAN access with device pairing, backups, cache limits, and a diagnostics
page. See [implementation status](docs/implementation-status.md) and the
[changelog](CHANGELOG.md).

## Run with Docker

```bash
cp .env.example .env      # optional: add TMDB_API_KEY for movies
docker compose up -d --build
```

Open <http://localhost:8096>.

## Run natively

Needs Python 3.13, [uv](https://docs.astral.sh/uv/), Node 26, and FFmpeg. Run
`chmod 600 .env` to keep your key private to your account.

```bash
cp .env.example .env      # backend/.env also works, and overrides this one
./scripts/dev.sh
```

Open <http://localhost:5173>. The API runs on port 8096, with docs at `/api/docs`.
`./scripts/healthcheck.sh` prints readiness. Both servers bind `0.0.0.0` by default,
so other devices on your LAN can reach them.

To serve the built UI from the API on a single port:

```bash
cd frontend && npm ci && npm run build && cd ../backend
FRONTEND_DIST=../frontend/dist uv run uvicorn app.asgi:app --host 0.0.0.0 --port 8096
```

## Metadata providers

| Provider | Covers | Setup |
|---|---|---|
| TVmaze | Series | None. Data is CC BY-SA 4.0, and FrameFlow shows the attribution. |
| TMDB | Movies, series | Free key from themoviedb.org, in `TMDB_API_KEY`. |

Without a TMDB key, search still works for series and tells you what is missing.

**If your ISP blocks TMDB** (common in India), there is nothing to do: those ISPs
block TMDB by faking DNS answers, and FrameFlow looks provider hostnames up with DNS
over HTTPS (Cloudflare `1.1.1.1`, then Google `8.8.8.8`), then checks TLS against the
real hostname as usual. On a Jio connection, `api.themoviedb.org` timed out through
system DNS and answered in about 0.5 s this way. Settings → Diagnostics → **Check
connections** shows what your network does. The options:

| Setting | Effect |
|---|---|
| `METADATA_DNS=auto` (default) | DNS over HTTPS; system DNS if DoH is unreachable |
| `METADATA_DNS=doh` | DNS over HTTPS only |
| `METADATA_DNS=system` | System DNS only. The DoH resolver never sees which providers you use. |
| `METADATA_PROXY_URL=http://host:port` | Send provider traffic through an HTTP(S) proxy, for networks that block more than DNS |

Only provider, artwork, catalog, and web-seed lookups use this. Torrent peers don't.

## Sources

Open **Settings → Manage sources**, or use **Add source** on a title. When auto-source
is enabled (Settings → Torrent Search), adding a title searches configured torrent
providers and attaches the best result automatically, prioritising 1080p. For series,
each season is searched individually.

- **Torrent file:** parsed on your machine, with no network contact.
- **Magnet link:** stored after validation. **Inspect** then asks peers for the file
  list. It downloads no media, and it leaves the swarm as soon as it has the list.
- **Torrent search:** Find torrents searches the indexers you enable, directly from
  the title page. TPB, YTS and EZTV each answer with JSON. Nyaa (anime and live
  action) is read from its RSS feed, and 1337x from its search pages, because
  neither publishes an API; those two are the first to break when a site changes
  shape, and a search that fails says so rather than reporting no results.
  1337x lists an info hash only on a result's own page, so it fetches the top
  `TORRENT_SEARCH_1337X_DETAIL_LIMIT` rows (10 by default) one page at a time.
- **Open catalogs:** set `CATALOG_INTERNET_ARCHIVE_ENABLED=true` to search Internet
  Archive items that declare a Creative Commons license or public-domain mark.
- **Download:** start downloading a source ahead of playback for smoother viewing.
  The download runs in the background and resumes where it left off. Playback reuses
  an already-downloading torrent, so there is no double work.

The Sources section on a title page is collapsed by default, showing a status summary
like "2 sources ready" or "1 downloading". Click to expand.

Adding your own source requires confirming that you are authorized. FrameFlow records
that locally but cannot verify it, and it never labels a source as legal. `.torrent`
files and magnet links can contain tracker passkeys, so they live in private files
under `torrent-state/` and not in the database.

The peer port stays closed until the first torrent operation. FrameFlow never configures
router port forwarding (UPnP and NAT-PMP are off), so to accept incoming peers you
must allow `TORRENT_LISTEN_PORT` on TCP and UDP yourself.

## Playback

Press **Play** on a title with a ready source. FrameFlow starts the torrent, fetches the
first seconds and the file's header, and starts the video when the startup buffer is
full. It then keeps the next stretch of video urgent while the rest downloads at low
priority. Seeking jumps straight to the new position.

- **What plays:** anything FFmpeg can read. FrameFlow asks the browser whether it can
  play the file's actual codecs (not just its extension). If it can, the file plays
  directly. If not (DivX/Xvid, WMV, MPEG-2, DTS audio, AVI, and so on), FrameFlow
  converts it to H.264/AAC HLS on this server while you watch. The player says which
  one is happening.
- **Conversion** reads straight from the torrent and works ahead of you, pausing once
  it is about two minutes ahead. Seeking to a part not converted yet restarts it there,
  which takes a few seconds. It uses the CPU only: a Raspberry Pi 5 converts a 1080p
  test pattern to 720p at about 4× real time, and real films are slower. One
  conversion runs at a time by default (`TRANSCODE_MAX_SESSIONS`).
- **Quality:** the screen icon chooses Original (direct play) or a converted 1080p,
  720p, or 480p. Conversion never upscales, so a profile larger than the picture
  converts at the picture's own size with that profile's higher bitrate ceiling.
  Widescreen releases need this: a 2.39:1 file sold as "1080p" is 1920×804, and
  offering it only 720p threw away a third of its height. `TRANSCODE_MAX_PROFILE`
  hides the larger choices on a machine that cannot keep up, and `TRANSCODE_NICE=0`
  stops conversion yielding CPU to the rest of the app when it needs all of it.
- **Start time** depends on the swarm. A file needs to arrive at least as fast as its
  bitrate: a 4 Mbit/s film needs about 0.5 MB/s. FrameFlow shows peers and speed while
  it waits, and explains when nothing arrives.
- **Stopping:** Back keeps downloaded data so you can resume quickly. The trash icon in
  the player stops and deletes this title's downloaded data.
- **Switching sources:** the layers icon lists other sources for the same title or
  episode, with how their last playback went. The current source keeps playing while
  the new one buffers at the same moment, then the player swaps. If the new one fails,
  nothing is interrupted. Different releases can start at slightly different points,
  and the player says so when their lengths differ.
- **Subtitles and audio:** the captions icon lists `.srt`, `.ass`, `.ssa`, and `.vtt`
  files from the torrent and text subtitles inside the video file, with delay and size
  controls. Browsers play only a file's first audio track. Choosing another track, or a
  subtitle from inside the file, switches to conversion. Subtitles inside the file
  appear as conversion reaches them. Image-based subtitles (PGS, VobSub) can't be shown.
- **Series:** a series page offers the episode to resume, or the next one after the
  last one you finished, in the order the metadata gives (never torrent order).
  Continue Watching keeps a series with its next episode until the finale. Near the
  end of an episode the player offers the next one; after it ends, a countdown starts
  it (Settings → Playback; Off waits for a click). Cancel dismisses it. FrameFlow does not
  offer intro or credit skipping, because files don't mark them reliably.
- **Seek bar:** three layers, like YouTube's or Netflix's. Amber is how far you have
  watched. A pale bar past the playhead is how far the browser has buffered. **Dark
  orange marks what has been downloaded from the swarm**, in as many pieces as there
  are: a file arrives in priority tiers, not in order, so the parts on disk are
  usually the opening, a stretch around the playhead, and the container index at the
  end, with gaps between them. Jumping into a gap means waiting; jumping into orange
  is instant.
- **Skipping:** the two circular arrows beside Play step back and forward ten
  seconds, and so do the left and right arrow keys.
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

## LAN access

FrameFlow binds to `0.0.0.0` by default, so other devices on the LAN can already
reach it. To enable device pairing (recommended for shared networks):

1. Set `ENABLE_LAN_ACCESS=true`. In Docker, also change the port line in
   `docker-compose.yml` to `"${APP_PORT:-8096}:8096"`. To use a hostname rather
   than the IP address, list it in `ALLOWED_HOSTS`.
2. Allow port 8096 on TCP from your LAN in the host firewall. Never forward it on
   your router: FrameFlow is not built for the internet.
3. On the other device, open `http://<server-ip>:8096`. It shows a pairing screen.
4. Get a code from **Settings → Devices → Pair a device** on a paired device or the
   server itself, or run `frameflow pair` (`docker compose exec frameflow frameflow pair`).
   Codes work once, for ten minutes.

The server's own browser is always trusted natively. In Docker every browser pairs,
because requests reach the container through Docker's network rather than loopback.
Paired devices can browse, play, change settings, and pair or unpair other devices.
Unpair them in Settings or with `frameflow devices` and `frameflow revoke <id>`.

Over plain HTTP on a LAN, the pairing cookie can be read by anyone who can watch
your network traffic. Use a network you trust, or put FrameFlow behind a TLS reverse
proxy (the cookie is marked Secure when the request is HTTPS).

## Storage

**Settings → Storage** shows disk use. Downloaded media is a cache: above
`PLAYBACK_MAX_CACHE_GIB` (default 30), the titles played longest ago are deleted first.
A title that is playing is never touched, so one large film can exceed the limit
until it stops. **Clear** removes one title's media or everything not playing; your
library, sources, progress, and settings are separate and stay.

## Data, backup, and restore

Everything lives under `APP_DATA_DIR` (`backend/data` natively, the `frameflow-data`
volume in Docker).

| Kept by backups | Disposable |
|---|---|
| `app.db`: library, My List, progress, settings, paired devices | `media-cache/`: downloaded media |
| `torrent-state/`: torrent files, magnet links, resume data, tracker credentials | `hls/`: converted segments |
| `artwork/`, if you tick **Include artwork** | `artwork/`, otherwise (fetched again) |

Make a backup from **Settings → Backups**, or with `scripts/frameflow backup` natively,
or `docker compose exec frameflow frameflow backup`. It uses SQLite's online backup, so
FrameFlow can keep running. Backups land in `backups/` as `.tar.gz` files readable only
by you. They contain watch history and tracker credentials, so keep them private.

Restore with FrameFlow stopped. The current database and torrent state move to
`pre-restore-<time>/` rather than being deleted.

```bash
scripts/frameflow restore backend/data/backups/frameflow-backup-….tar.gz

docker compose stop frameflow
docker compose run --rm frameflow frameflow restore /data/backups/frameflow-backup-….tar.gz
docker compose start frameflow
```

A restore refuses archives with unexpected files, links, or unsafe paths, damaged
databases, and backups from a newer FrameFlow. An older backup is migrated as it is
restored.

## Upgrading

1. Make a backup.
2. Pull, then `docker compose up -d --build`, or rebuild natively.
3. Migrations run automatically at startup. [CHANGELOG.md](CHANGELOG.md) lists what
   each version changes, including anything that needs your attention.

To build a versioned image to keep or move to another machine, run
`scripts/release.sh` from a clean checkout. It writes
`dist/frameflow-<version>-<arch>.tar.gz` and a checksum; load it with `docker load`.

## Diagnostics

**Settings → Diagnostics** shows the version and build, database schema, FFmpeg,
the torrent engine and peer port, how provider hostnames are resolved, cache use,
what is playing, server memory and CPU, and recent problems. **Download diagnostics**
saves the same report for a bug report. It holds no keys, file paths, titles, or
viewing history.

## Security

- Binds to `0.0.0.0` by default. LAN device pairing guards access from other devices.
- `Host` and `Origin` checks guard against DNS rebinding and cross-site writes.
- API keys and tracker credentials stay on the server and are redacted from logs.
- No analytics or telemetry. The browser only talks to FrameFlow, which fetches
  metadata and artwork itself.
- [docs/threat-model.md](docs/threat-model.md) maps each threat to its defence and
  its test.

## Platforms

Tested on a Raspberry Pi 5 (Debian 13, arm64), natively and in Docker, with
Chromium 156. Docker images build for the machine they are built on; amd64 is
expected to work (libtorrent, FFmpeg, and the Python wheels exist for it) but has
not been tested here, nor have macOS, Windows, Firefox, or Safari.

More: [architecture](docs/architecture.md), [API](docs/api.md),
[troubleshooting](docs/troubleshooting.md).
