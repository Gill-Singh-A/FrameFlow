# Changelog

## 1.2.0 (2026-11-09)

### New features

- **Auto-source on add:** when torrent search is enabled, adding a title
  automatically searches configured providers and attaches the best result,
  prioritising 1080p. For series, each season is searched individually.
- **Background download:** start downloading a source ahead of playback from
  the title page. The download runs in the background, resumes where it left
  off, and playback reuses an already-downloading torrent with no double work.
- **Buffer visualization:** the seek bar shows how far ahead the browser has
  buffered, like YouTube's or Netflix's gray bar.
- **Collapsible sources panel:** the Sources section on a title page is
  collapsed by default, showing a status summary ("2 sources ready",
  "1 downloading"). Click to expand.

### Changes

- The server binds `0.0.0.0` by default (was `127.0.0.1`). Other devices on
  the LAN can reach it without setting `APP_HOST`. Device pairing still guards
  access when `ENABLE_LAN_ACCESS=true`.
- The media title is shown in the player during playback.
- Removing a title with an active download stops the download cleanly instead
  of refusing.

### Fixes

- **Loading moved out of the way:** the startup, conversion and buffering
  spinners sit in the bottom-right corner instead of covering the middle of the
  picture, and a brief stall has to last a moment before anything is shown, so
  a hiccup during smooth playback no longer flashes a spinner over the film.
- **Subtitles no longer run out a few seconds after being chosen:** cues from
  inside a file arrive as conversion writes them, and were refetched only every
  10 seconds, so on a machine where conversion runs barely ahead of the picture
  the subtitles stopped almost at once. A fresher copy is now fetched as soon as
  the cues on screen stop reaching far enough ahead, and it loads behind the one
  playing, so no cue blinks out while it arrives.
- A subtitle chosen from inside the file is now shown once conversion starts,
  instead of staying loaded but hidden.
- Subtitle delay and the lift above the control bar are applied when a track
  finishes loading. A `<track>` reports that on itself and the event does not
  bubble, so React never delivered it and the settings were applied late or not
  at all.

## 1.1.0 (2026-11-08)

### Renamed to FrameFlow

The product was called Lantern up to 1.0.0. Everything now says FrameFlow:

- The administration command is `frameflow` (`scripts/frameflow` natively, and
  `docker compose exec frameflow frameflow …` in Docker).
- The Compose service is `frameflow`, the image `frameflow:<version>`, and the data
  volume `frameflow-data`. **Moving your data:** Compose names volumes after the
  project, so the old one is `<project>_lantern-data` (`frameflow_lantern-data` in a
  checkout named FrameFlow). Copy it into the new volume before starting:

  ```bash
  docker compose down
  docker volume create frameflow_frameflow-data
  docker run --rm -v frameflow_lantern-data:/from:ro -v frameflow_frameflow-data:/to \
    alpine sh -c 'cp -a /from/. /to/'
  docker compose up -d
  ```

  The old volume stays until you delete it (`docker volume rm frameflow_lantern-data`).
- New backups are named `frameflow-backup-…`. Backups named `lantern-backup-…`
  still list, download, and restore.
- Paired LAN devices need pairing again, because the device cookie was renamed.
  The player's remembered volume resets once, for the same reason.
- The build arguments are `FRAMEFLOW_VERSION` and `FRAMEFLOW_BUILD_COMMIT`.

### Also new

- A title page with no source says that the library holds descriptions, not
  video, and searches the enabled open catalogs for the title; what you add attaches
  to it. Library cards can remove a title, after confirmation.

## 1.0.0 (2026-11-08)

The first release. The known gaps are listed at the end.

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
  and restore, diagnostics, and `frameflow` administration commands.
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
- **One server per data directory.** A second FrameFlow on the same `APP_DATA_DIR`
  refuses to start (the data directory holds a lock file, `.frameflow.lock`).

### Known limitations

- Fetching magnet metadata has been proven on a local swarm; one attempt against a
  public swarm timed out.
- Conversion uses the CPU only, and has been tested on synthetic files, not a
  full-length film from a public swarm.
- Image-based subtitles (PGS, VobSub) are not shown.
- Tested on Raspberry Pi 5 (arm64) with Chromium only.
- The CI workflow has never run, as the repository has no remote yet.
