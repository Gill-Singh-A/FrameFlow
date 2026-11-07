# Troubleshooting

**TMDB fails with a connection or TLS error.** Some ISPs block
`api.themoviedb.org`. Lantern defaults to `api.tmdb.org`, which is the same service.
If that is blocked too, set `TMDB_API_BASE_URL` to the host that works on your
network. Test with `curl -I https://api.tmdb.org/3/configuration`; a 401 means the
host is reachable.

**Search says TMDB is not set up.** Add `TMDB_API_KEY` and restart. Series still work
through TVmaze, but movies need TMDB.

**A provider is "temporarily paused".** After 5 failed calls the circuit breaker
pauses it for 30 seconds. The library keeps working, and saved search results are
shown, labelled, when they exist.

**Startup says `ENABLE_LAN_ACCESS=true is refused`.** This is intended. LAN access
needs authentication, which arrives in Phase 6.

**Requests return `host_not_allowed`.** Use `localhost` or `127.0.0.1`. A browser
opening any other hostname is rejected as protection against DNS rebinding.

**Diagnostics show FFmpeg as degraded.** Install FFmpeg, or point `FFMPEG_PATH` and
`FFPROBE_PATH` at it. Nothing needs it until later phases.

**Inspect says no peers responded.** Nobody in the swarm supplied the file list in
time. A magnet needs at least one reachable peer that has the metadata, so try again
later, raise `TORRENT_METADATA_TIMEOUT_SECONDS`, or import the `.torrent` file, which
needs no peers at all.

**A video takes a long time to start, or keeps buffering.** The swarm is slower than
the video's bitrate. Open the player's statistics (the gauge icon) to see peers and
speed. More peers, or a smaller `PLAYBACK_STARTUP_BUFFER_SECONDS`, help it start
sooner; nothing can make it play smoothly below its bitrate.

**Subtitles don't appear in the menu.** Lantern lists subtitle files that are inside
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
Lantern rejects the whole torrent rather than repairing it.

**Playwright cannot find a browser on ARM Linux.** Use the system browser:
`PLAYWRIGHT_CHROMIUM_PATH=/usr/bin/chromium npm run test:e2e`.
