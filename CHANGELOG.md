# Changelog

## 1.0.0 (2026-11-08)

The first release. Everything in the specification's phases 0 to 6 is in place; the
known gaps are listed at the end.

### Highlights

- **Library:** metadata from TMDB and TVmaze, cached for offline use, with manual
  match correction, My List, genres, and Continue Watching.
- **Sources:** `.torrent` and magnet imports after a rights confirmation, an
  allow-listed Internet Archive catalog, strict manifest validation, and file choice.
- **Playback while downloading:** HTTP range streaming from a piece-aware reader,
  priority windows that follow seeks, buffering and recovery, resume, and progress.
- **Source switching** at the same moment, with continuity warnings.
- **Conversion:** files the browser can't play are converted to HLS from the torrent
  as it downloads, with quality, audio track, and subtitles from inside the file.
- **Series:** Up Next in metadata order, and a Next Episode countdown.
- **Operations:** LAN access with device pairing, cache limits and clearing, backups
  and restore, diagnostics, and `lantern` administration commands.
- **Networks that block TMDB:** provider hostnames resolve over DNS over HTTPS.

### Upgrading from development builds (0.1.0)

Back up first (`sqlite3 app.db ".backup copy.db"` works on 0.1.0). Then:

- **Migrations** `0001` to `0004` run automatically at startup. `0004` adds
  `paired_devices` and `pairing_codes`; it changes no existing table.
- **The cache limit is now enforced.** `PLAYBACK_MAX_CACHE_GIB` (default 30) used to
  be ignored. Downloaded media beyond it is deleted, oldest-played first, about five
  minutes after startup and after each session ends. Raise it before upgrading if
  you keep more than 30 GiB cached.
- **`ENABLE_LAN_ACCESS=true` is accepted now** instead of refusing to start, and it
  requires pairing. `LOCAL_AUTH_REQUIRED=false` with LAN access is refused.
- **DNS over HTTPS is the default** for provider lookups (`METADATA_DNS=auto`). Set
  `METADATA_DNS=system` to keep the old behaviour.
- **One server per data directory.** A second Lantern on the same `APP_DATA_DIR`
  refuses to start (the data directory holds a lock file, `.lantern.lock`).

### Known limitations

- Fetching magnet metadata has been proven on a local swarm; one attempt against a
  public swarm timed out.
- Conversion uses the CPU only, and has been tested on synthetic files, not a
  full-length film from a public swarm.
- Image-based subtitles (PGS, VobSub) are not shown.
- Tested on Raspberry Pi 5 (arm64) with Chromium only.
- The CI workflow has never run, as the repository has no remote yet.
