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

**Playwright cannot find a browser on ARM Linux.** Use the system browser:
`PLAYWRIGHT_CHROMIUM_PATH=/usr/bin/chromium npm run test:e2e`.
