# Architecture

FrameFlow is a modular monolith: one FastAPI process serves the API and the built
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

**libtorrent in-process.** libtorrent 2.1.1 ships `manylinux` aarch64
wheels for Python 3.13, so no sidecar is needed. A spike on a Raspberry Pi 5 ran two
real sessions over loopback: 10 mid-file pieces requested through
`set_piece_deadline` arrived hash-verified in 0.92s, with 2.6 MB of a 64 MB file
downloaded. The `TorrentEngine` interface still isolates the binding, so it could move
to a sidecar process without touching the rest of the app.
The spike hit deprecation warnings on `add_torrent(dict)`, `add_files`, and the
`create_torrent(file_storage)` constructor, so the adapter should use their
replacements.

**Metadata never authorizes media.** Adding a title stores a description only. No
code path leads from a metadata result to a torrent.

**Artwork references, not URLs.** Columns such as `poster_cache_key` hold
`<provider>/<ref>`. Each provider validates a reference against a strict pattern
before mapping it to its own image host, so a client cannot steer the server toward
an arbitrary address. The browser only ever talks to FrameFlow. Redirects are off, and
files are verified by magic bytes.

**Documentaries.** `is_documentary` is independent of `media_type`, so films
(`documentary`) and documentary series (`series`) are both represented.

**Single title table.** `MediaItem` holds movies and series; `Season` and `Episode`
hang off it, rather than a separate `Series` entity duplicating a title's fields.

**Match correction rebuilds episodes.** It is refused if the series has episode
progress, because that progress would point at deleted rows. The refusal is
deliberate until a safe remapping exists.

**LAN access fails closed.** It is off by default, and enabling it without device
pairing (`LOCAL_AUTH_REQUIRED=false`) stops startup. The Docker image binds `0.0.0.0`
only inside the container, and Compose publishes it to the host's loopback.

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

**The manifest is a table, not JSON.** `TorrentFile` rows replace a
`file_manifest_json` column. Only video and subtitle files get rows; others are only counted.

## Streaming

A playback session owns one torrent. The browser asks for byte ranges, and each read
waits only for the pieces it covers, giving them deadlines. A monitor loop keeps the
pieces around the playhead urgent and reports buffer health. The tiers, highest
first, are: pieces a read is waiting on and an MP4's trailing index (7); the next
startup-buffer span and the container header (6); the rest of the forward window and
a short rewind margin (5); the rest of the file (1).

Several of these rules came from failures seen against real swarms, so each is pinned
by a test or a measurement:

- **The rest of the file is always wanted at priority 1.** When nothing is wanted,
  libtorrent calls the torrent finished and drops its seeds as redundant. When the
  playhead later wanted more, the seed was still in the peer list but no longer a
  connection candidate, so playback stalled for good. Keeping redundant connections
  instead stops Internet Archive's redirecting web seeds from delivering anything.
- **No sequential mode.** With HTTP web seeds it overrides piece priorities, so an
  index at the end of an MP4 never arrived while the start downloaded in order.
- **Web-seed requests are capped at 512 KiB.** At the 16 MiB default, libtorrent's
  web-seed client fetched arbitrary runs regardless of priority.
- **Direct piece fetching for catalogs.** libtorrent's web-seed client also never
  completed a piece that spans a file boundary on Internet Archive, even though the
  same bytes, fetched over HTTP, matched the piece hash. For allow-listed catalogs,
  `torrent/webseed.py` fetches urgent pieces itself, checks the SHA-1, and hands them
  to libtorrent with `add_piece()`, which checks again. Requests and redirects must
  stay on the catalog's hosts. User-supplied torrents never use this path, because
  their web-seed URLs are untrusted.
- **The MP4 index is located, not guessed.** Many files keep `moov` after the media.
  The top-level box headers in the first 64 KiB give its exact range, which becomes
  top priority, and startup waits for it. A fast-start file needs nothing extra.
- **Reads from disk only after verification.** A file needs a non-zero priority before
  its bytes are read: with priority 0, libtorrent keeps pieces in a hidden part file,
  and `have_piece()` is true while the file itself does not exist.
- **Bitrate is sanity-checked.** Buffers are sized from size and duration. A metadata
  runtime can describe another cut, and an implausible rate would shrink the windows
  to a couple of pieces, so it is ignored until the browser reports the real duration.
- **Closing waits for readers.** The reader is closed first, which fails any read still
  waiting on a piece, and data is removed only after every stream has finished. The
  file descriptor is lock-guarded, because a closed number can be reused for another
  file.

## What the seek bar shows

Three layers, drawn as plain elements behind the range control: how far the viewer
has watched, how far the browser has buffered, and which parts of the file are on
disk. The last of these is the only one the server can know, and it is reported as
**several ranges**, not one number. Playback fills a file in priority tiers rather
than in order, so what is downloaded is typically the opening, a stretch around the
playhead, and the trailing MP4 index, with gaps between them; a single bar from the
start would claim bytes that are not there. `torrent/pieces.py` turns the file's
piece bitmap into those ranges, merging across the smallest gaps until at most 64
remain so that a torrent with small pieces cannot inflate the status response.
Merging can only overstate a gap as filled, never a run as missing.

The ranges are fractions of the file, and the player lays them straight onto a
timeline measured in seconds. That assumes a constant bitrate, the same
approximation the buffer estimate already makes, and it is wrong by a little on a
variable-bitrate file. `buffer.buffered_seconds` cannot be used for this: it is
contiguous bytes from the playhead, capped at the forward window, so it says nothing
about the rest of the file.

The control needed its own track for any of this to be visible. A native
`input[type=range]` paints an opaque track, which covered the layers behind it
completely — the buffer bar had never been visible in Chromium. The input now draws
only its thumb, and the three bars are drawn as elements under it.

## Source switching

A switch is a second session at the same moment, not a change to the first. The
old session keeps streaming while the new one fills its startup buffer, so a failed
switch interrupts nothing. When the new session is ready, the player navigates to it,
and leaving the old page stops the old session. The server checks that the new file
belongs to the same title and episode, and passes along the duration the browser
reported, so the new playhead lands at the same moment and not just the same byte.

## Tracks and subtitles

ffprobe runs on the cache file once the session is ready, with only the `file`
protocol allowed, so file contents cannot make it open a URL. Its duration replaces
the metadata estimate. Its output is read until the end of the stream: `read(n)` on a
pipe returns what is available so far, and an early version cut the JSON short.

External subtitle files are selected with the video. FFmpeg converts them with the
input format forced and only `pipe` allowed. Format detection would otherwise let a
"subtitle" that is really a playlist make FFmpeg fetch URLs; with the format forced,
it parses as empty subtitles. Subtitles inside the file come from conversion (below).

## Direct play and conversion

The server can't know what the viewer's browser plays, so it describes the probed
file as a MIME type with codec strings (`video/mp4; codecs="avc1.640028, mp4a.40.2"`)
and the player asks `canPlayType`. A codec with no browser name at all (MPEG-4 Part 2,
WMV, MPEG-2, DTS, TrueHD) needs conversion, and the reason names the codec. If the
browser later fails anyway with a decode or unsupported-source error, the player asks
for conversion instead of showing an error. Containers no browser opens (AVI, TS)
start converted.

**Reading the torrent.** FFmpeg needs to seek (an MKV's cues, an AVI's index), so a
pipe won't do, and reading the cache file directly would read holes as zeros. A small
HTTP server on 127.0.0.1 at a random port serves each converting session's file under
an unguessable path, through the same piece-aware reader as browser playback. FFmpeg
may use only `http` and `tcp`, and the URL never comes from the torrent. A read that
times out keeps waiting while the session lives, because a short body would look like
the end of the file. FFmpeg's reads move the session's priority window, just as a
browser's range requests do in direct play.

**A fixed segment grid.** Segment *n* always starts at *n* × 6 s. A keyframe is forced
at each boundary, measured on timestamps copied from the input (`-copyts`), so every
run cuts in the same places. That lets the server publish the whole VOD playlist from
the probed duration at once, so the player knows the length and can seek anywhere,
and restart FFmpeg at any segment (`-ss` to the boundary, `-start_number n`) when a
request falls outside what the current run is producing. Segments from different runs
line up because their timestamps are absolute.

**Quality profiles are a ceiling, not a size.** The scale filter clamps the output
to `min(profile.height, ih)`, so no profile ever upscales, and the only reason to
leave one out of the menu is that it would produce the same picture as a smaller one.
The first rule compared the profile's height against the source's and so hid 1080p
from every widescreen release: a 2.39:1 file sold as "1080p" is stored 1920×804, and
804 is below 1080. The menu offered only 720p, which downscaled a native-height
picture to 1720×720 for no reason. The rule is now every profile that really scales
the source down, plus the smallest one that reaches it unscaled. Measured on a Pi 5
with a 1920×804 10-bit HEVC episode, the two cost nearly the same, because software
HEVC decoding dominates and scaling down saves little: 1.35× real time at the 1080p
profile against 1.46× at 720p. `TRANSCODE_MAX_PROFILE` caps the list for a machine
where that is not true.

**Conversion yields CPU by default, and can be told not to.** FFmpeg runs at
`nice 10` so that playback, range requests and the API stay responsive while it
works. On a machine where conversion cannot keep up, that handicap is the wrong
trade, so `TRANSCODE_NICE` sets the level and `0` removes it. Negative levels need
privilege; `nice` warns and runs the process at normal priority without it.

**Throttling.** FFmpeg would otherwise convert, and pull from the swarm, a whole film
nobody is watching yet. Once it is more than `TRANSCODE_AHEAD_SECONDS` ahead of the
last requested segment, it is paused with SIGSTOP, and resumed at half that. It runs
under `nice`, in its own process group, and is killed when the session stops or
restarts; segments are written atomically (`temp_file`) and deleted with the session.

**Generations.** A change of quality or audio track starts a new generation with new
segment names. Requests for an old generation return 410, which makes the player
reload, so segments with different settings are never mixed. Text subtitle streams
are extracted by every run into WebVTT files (`-flush_packets 1`), and the subtitle
endpoint merges and deduplicates the cues of all runs, dropping any payload line that
could be read as a timing line.

## Series

Episode order comes from metadata: numbered seasons, then episode numbers. Specials
(season 0) are left out of the order, because where they fall can't be known from
numbers alone. Up Next is decided by the most recently touched episode: resume it if
unfinished, otherwise the next one. Continue Watching keeps a series with its next
episode until the last one is finished. The next-episode lookup prefers the current
source, so a season pack keeps playing from one torrent. The player starts the next
episode only after the current session has stopped, which frees its torrent and
conversion slots.

## Provider networking

Indian ISPs, among others, block TMDB by answering DNS queries with their own address;
the servers stay reachable. The shared outbound client, used for providers, artwork,
catalogs, and web seeds but never torrent peers, gets a custom httpcore network
backend. It resolves hostnames with DNS over HTTPS against resolvers addressed by IP
(`1.1.1.1`, `8.8.8.8`), so the lookup needs no DNS of its own, and connects to those
addresses. httpcore passes the request's hostname separately for TLS, so certificates
are still checked against the real name, and a wrong answer can only fail to connect.
Answers outside public unicast space are refused. `auto` falls back to system DNS when
DoH is unreachable. httpx offers no backend option, so the transport rebuilds its pool
with httpx's own defaults; a test fails if that internal moves. TMDB also falls back
between its two API hostnames. Diagnostics tells DNS blocking apart from an outage by
checking whether the system resolver's addresses accept a connection while the DoH
addresses do, trying IPv4 first so a missing IPv6 route isn't mistaken for blocking.

## Indexers without an API

Three indexers answer with JSON. Two do not: Nyaa publishes an RSS feed, and 1337x
publishes only its own search pages. Both therefore hand the app untrusted markup.

`html.parser` tokenises both, deliberately, the feed included. It is in the standard
library, so no parser dependency enters the project; it never resolves or expands
entity declarations, so a hostile feed cannot mount an entity-expansion attack through
it, which `xml.etree` would admit; and it reads unclosed markup as tag soup instead of
raising, which is what a page cut short by the fetch cap needs. The trade is weaker
feed validation, which the readers make up for by trusting no field: a record whose
hash is not forty hex characters, or whose size or peer counts do not parse, is
dropped rather than guessed at, and a truncated record is dropped with it. Readers in
`providers/torrent_search/scrape.py` are `str` in, data out, with no I/O, so every
awkward case is a fixture.

Table cells are keyed by their `class` tokens rather than column position, so a column
added or reordered upstream costs nothing, and only text sitting directly in a cell
counts — the size cell holds a nested span, and counting that too would run two
numbers together. A 1337x query lands inside a URL path rather than a parameter, so
every reserved character is encoded and dots along with them, since a bare `..` would
walk the request to a different endpoint.

1337x lists an info hash only on a result's own page, so a search costs one request
for the list plus one for each result followed. `TORRENT_SEARCH_1337X_DETAIL_LIMIT`
bounds that fan-out to the best-seeded rows. One unreadable result page costs one
result; when every one of them is refused, the provider reports itself unavailable
rather than returning an empty list, because an indexer that is blocking the client
and an indexer with nothing to offer are not the same answer. For the same reason a
403 from an indexer that takes no credentials says the client was refused, not that a
key was rejected, and a redirect is an error rather than an empty page, since the
outbound client does not follow redirects and reading a redirect's body would look
like "nothing found".

## Cache policy

Downloaded media is measured in allocated blocks, since torrent files are sparse until
their pieces arrive. Every five minutes, and after each session stops, caches beyond
`PLAYBACK_MAX_CACHE_GIB` are deleted in order of last playback, skipping any torrent
the engine has open. Resume data goes with its cache, since it describes pieces that
are gone. There is no per-session limit: keeping only a window of a file would mean
marking the rest unwanted, and libtorrent then drops seeds and never reconnects (see
Streaming). A film larger than the limit therefore stays whole until it stops.

## LAN access and pairing

Off by default. With `ENABLE_LAN_ACCESS=true`, a pure ASGI middleware lets loopback
clients through as before and requires a paired-device cookie on every other API
request; the web app's own files, liveness, and pairing stay open so the pairing
screen can load. Pairing codes are 8 characters from a 31-letter alphabet without
look-alikes, single-use, ten minutes long, and stored as SHA-256 hashes, like device
tokens. Wrong guesses are rate-limited per address and overall and count against all
live codes, which are void after ten. On a LAN the Host check also accepts IP
literals, because DNS rebinding needs a name; Origin on writes must match the request's
own host. Codes come from a trusted browser or from `frameflow pair`, which writes to the
database directly, so Docker deployments, where no browser is loopback, can pair
their first device.

## Backups

The database is copied with SQLite's online backup API, safe beside a writing server,
into a 0600 tar.gz with the torrent state, optionally artwork, and a manifest. Restore
is a command because it replaces the database: the server holds an exclusive `flock`
on `.frameflow.lock` in the data directory, and restore refuses while it is held, which
also stops two servers sharing one directory. A restore whitelists archive members,
checks integrity and that the schema is a revision this version knows, moves the
current files to `pre-restore-<time>/`, and migrates.

## Known limitations

- Metadata fetched by Inspect has been proven on the local fixture swarm only.
- A source slower than the file's bitrate will rebuffer. Internet Archive delivered
  0.2 to 0.9 MB/s here, against about 0.5 MB/s needed for the test film.
- Switching to another file of the same torrent is refused; it would need two
  sessions on one torrent.
- Conversion uses the CPU only (libx264). Hardware encoders are not used. A Pi 5 runs
  a 1080p test pattern to 720p at about 4× real time; real films are slower, and a
  conversion slower than real time will rebuffer.
- Seeking into a part not converted yet restarts FFmpeg there, which takes a few
  seconds plus however long the swarm takes to deliver that part.
- A subtitle cue that started before a restart point is missing from that run; an
  earlier run may have it.
- Image-based subtitles (PGS, VobSub) are not shown. Burning them into the video
  would need a separate conversion per subtitle choice.
- During a source switch, the old and new sessions can both be converting until the
  player swaps, so a switch may briefly exceed `TRANSCODE_MAX_SESSIONS`.
- Conversion has been tested on synthetic files from a local swarm and local web
  seeds, not yet on a full-length film from a public swarm.
- Device pairing over plain HTTP exposes the cookie to anyone who can watch the LAN
  traffic. A TLS reverse proxy fixes that; FrameFlow doesn't terminate TLS itself.
- Paired devices are all equally trusted; there are no per-person roles.
- When a read times out, the stream ends short and the player reconnects. uvicorn
  still logs that as an ASGI error, although nothing has failed.
- Removing an inspected magnet's cached folder relies on `delete_data`; Inspect itself
  writes no payload.

- `metadata_cache` entries are never pruned. Growth is slow, but a cleanup job
  should cover it eventually.
- Rate limiters and job tracking are in-process. That matches the single-process
  design and would need rework for multiple workers.
- SQLite returns naive datetimes, so API timestamps lack a UTC offset.
