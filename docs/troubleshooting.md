# Troubleshooting

**TMDB fails with a connection or TLS error.** Usually your ISP blocks it. Many
Indian ISPs (Jio among them) answer DNS queries for TMDB with their own address, so
connections time out. Open Settings → Diagnostics → **Check connections**:

- *"Your network's DNS blocks it; FrameFlow gets through with DNS over HTTPS"*: nothing
  to do.
- *"Unreachable … set METADATA_DNS=auto"*: you chose `METADATA_DNS=system`. Switch
  back to `auto`.
- *Unreachable* with DoH on: your network blocks the DoH resolvers too, or blocks
  more than DNS. Point `METADATA_DOH_URLS` at a DoH resolver your network allows, or
  set `METADATA_PROXY_URL` to an HTTP(S) proxy you can use.

FrameFlow also falls back between `api.tmdb.org` and `api.themoviedb.org` on its own;
Diagnostics shows which one it is using. To test a host by hand, compare
`curl -I https://api.themoviedb.org/3/configuration` (system DNS) with the same
command plus `--doh-url https://1.1.1.1/dns-query`; a 401 means the host answered.

**Search says TMDB is not set up.** Add `TMDB_API_KEY` and restart. Series still work
through TVmaze, but movies need TMDB.

**A provider is "temporarily paused".** After 5 failed calls the circuit breaker
pauses it for 30 seconds. The library keeps working, and saved search results are
shown, labelled, when they exist.

**Startup says `needs LOCAL_AUTH_REQUIRED=true`.** This is intended. FrameFlow won't
serve a network without device pairing, so `LOCAL_AUTH_REQUIRED=false` can't be
combined with `ENABLE_LAN_ACCESS=true`.

**Requests return `host_not_allowed`.** Use `localhost` or `127.0.0.1`, or with LAN
access on, the server's IP address. Any other hostname must be listed in
`ALLOWED_HOSTS`; unlisted names are rejected as protection against DNS rebinding.

**Another device shows "Pair this device".** LAN access is on and that device isn't
paired. Get a code from Settings → Devices on a paired device, or run `frameflow pair`
on the server (`docker compose exec frameflow frameflow pair`), and enter it within ten
minutes. A code works once. "Too many requests" means five wrong codes in a minute:
wait a minute.

**The server's own browser asks to pair, in Docker.** Expected with LAN access on:
requests reach the container through Docker's network, not loopback. Pair it like
any other device.

**Another device can't connect at all.** Check that `ENABLE_LAN_ACCESS=true`, that
Docker publishes the port beyond loopback (README, "LAN access"), and that the host
firewall allows TCP 8096.

**Startup says "Another FrameFlow is using …".** Two servers can't share one data
directory. Stop the other one, or give this one its own `APP_DATA_DIR`. The lock is
released when the other process ends; there is no stale lock file to delete.

**Restore says "FrameFlow is running".** Stop the server first (`docker compose stop
frameflow`), then restore, then start it. A restore also refuses archives from a newer
FrameFlow, damaged databases, and archives with unexpected or unsafe contents.

**Downloaded titles disappear from Storage.** Above `PLAYBACK_MAX_CACHE_GIB`, FrameFlow
removes the media of the titles played longest ago. The titles, sources, and progress
stay; playing again downloads again. Raise the limit to keep more.

**Diagnostics show FFmpeg as degraded.** Install FFmpeg, or point `FFMPEG_PATH` and
`FFPROBE_PATH` at it. Track discovery, subtitle conversion, and conversion of formats
the browser can't play need it; files the browser plays directly still work.

**Inspect says no peers responded.** Nobody in the swarm supplied the file list in
time. A magnet needs at least one reachable peer that has the metadata, so try again
later, raise `TORRENT_METADATA_TIMEOUT_SECONDS`, or import the `.torrent` file, which
needs no peers at all.

**A video takes a long time to start, or keeps buffering.** The swarm is slower than
the video's bitrate. Open the player's statistics (the gauge icon) to see peers and
speed. More peers, or a smaller `PLAYBACK_STARTUP_BUFFER_SECONDS`, help it start
sooner; nothing can make it play smoothly below its bitrate.

**Subtitles don't appear in the menu.** FrameFlow lists subtitle files that are inside
the torrent, plus tracks inside the video file. A subtitle file must match the video:
in an episode pack, it must name the same episode. Subtitles inside the video are
listed but can't be shown until conversion arrives.

**A switch says the new source isn't sending data.** That source has no reachable
peers right now. You keep watching the previous source; try again later.

**"Conversion failed".** The message ends with FFmpeg's last line. Check Settings →
Playback: conversion must be on and FFmpeg found. A file with no video stream, or with
no stated length, can't be converted.

**Converted playback keeps buffering.** The server converts slower than real time, or
the swarm is slow. Pick a lower quality (screen icon), set `TRANSCODE_PRESET` to
`superfast` or `ultrafast`, or play files the browser can open directly. The
statistics overlay shows how far conversion has got.

**"Another video is already being converted."** Only `TRANSCODE_MAX_SESSIONS`
conversions run at once (default 1). Stop the other one, or raise the limit if the
CPU can take it.

**Subtitles from inside the file show only some lines.** They come from conversion, so
lines appear as it reaches them, and the player reloads them every 10 seconds.

**"This browser can't play this file's format, and conversion is turned off."** Set
`TRANSCODE_ENABLED=true` (the default) and make sure FFmpeg is installed, or try a
source in a format the browser plays.

**A torrent is refused as unsafe.** Its manifest has a path that could escape the
storage folder, such as `..`, an absolute path, a device name, or a symbolic link.
FrameFlow rejects the whole torrent rather than repairing it.

**Playwright cannot find a browser on ARM Linux.** Use the system browser:
`PLAYWRIGHT_CHROMIUM_PATH=/usr/bin/chromium npm run test:e2e`.
