"""Playback session routes, including the byte-range media stream."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Header, Path, Query, Request, status
from fastapi.responses import FileResponse, Response, StreamingResponse

from app.api.deps import ContainerDep
from app.core.errors import AppError
from app.core.logging import get_logger
from app.media.ranges import ByteRange, UnsatisfiableRange, clamp, parse_range
from app.schemas.playback import (
    AudioTrack,
    BufferInfo,
    CreateSessionRequest,
    DeliveryOut,
    DeliveryRequest,
    DirectPlayOut,
    NetworkInfo,
    NextEpisodeOut,
    ProgressRequest,
    ProgressResponse,
    QualityOut,
    SeekRequest,
    SessionOut,
    SubtitleTrack,
    SwitchRequest,
    TracksOut,
    VideoTrack,
)
from app.services.artwork import artwork_url
from app.services.playback import LiveSession, PlaybackManager
from app.torrent.engine import ReadTimeoutError, TorrentEngineError

log = get_logger(__name__)
router = APIRouter(prefix="/playback", tags=["playback"])

SessionId = Annotated[str, Path(pattern=r"^[0-9a-f-]{36}$")]
CHUNK_BYTES = 256 * 1024


def _token(query_token: str | None, header_token: str | None) -> str | None:
    return header_token or query_token


TokenQuery = Annotated[str | None, Query(alias="token", max_length=128)]
TokenHeader = Annotated[str | None, Header(alias="X-Playback-Token", max_length=128)]


def _live(container: ContainerDep, session_id: str, token: str | None) -> LiveSession:
    return container.playback.get(session_id, token)


def delivery_out(manager: PlaybackManager, live: LiveSession) -> DeliveryOut:
    state, message = manager.delivery_state(live)
    status = live.transcoder.status() if live.transcoder else None
    converted = None
    if status and status.run_start is not None:
        seconds = manager.settings.transcode_segment_seconds
        converted = float((status.run_start + status.produced) * seconds)
        if live.duration:
            converted = min(converted, live.duration)
    profile = live.profile or (manager.default_profile(live) if live.info else None)
    return DeliveryOut(
        mode=live.delivery,
        state=state,
        message=message,
        profile=profile.id if profile and live.delivery == "hls" else None,
        audio_stream=live.audio_stream if live.delivery == "hls" else None,
        generation=live.generation,
        playlist_url=(
            f"/api/v1/playback/sessions/{live.id}/master.m3u8?token={live.token}"
            f"&g={live.generation}"
            if state == "ready"
            else None
        ),
        converting=status.state if status else ("idle" if live.delivery == "hls" else None),
        converted_until_seconds=converted,
    )


def to_out(manager: PlaybackManager, live: LiveSession) -> SessionOut:
    startup = manager.startup_bytes(live)
    return SessionOut(
        id=live.id,
        token=live.token,
        stream_url=f"/api/v1/playback/sessions/{live.id}/stream?token={live.token}",
        media_id=live.media_id,
        episode_id=live.episode_id,
        source_id=live.source_id,
        source_name=live.source_name,
        file_name=live.file_name,
        media_title=live.media_title,
        content_type=live.format.content_type,
        playability=live.format.playability,
        status=live.status,
        message=live.message,
        size_bytes=live.size,
        duration_seconds=live.duration,
        resume_position_seconds=live.resume_position,
        buffer=BufferInfo(
            buffered_bytes=live.buffered_bytes,
            buffered_seconds=round(live.buffered_bytes / live.byte_rate, 1),
            startup_bytes=startup,
            startup_progress=1.0 if startup == 0 else min(live.buffered_bytes / startup, 1.0),
            downloaded_spans=[
                (round(start / live.size, 5), round(end / live.size, 5))
                for start, end in live.downloaded
            ]
            if live.size
            else [],
        ),
        network=NetworkInfo(
            peers=live.network.peers,
            seeds=live.network.seeds,
            download_rate=live.network.download_rate,
            upload_rate=live.network.upload_rate,
            downloaded_bytes=live.network.downloaded_bytes,
        ),
        delivery=delivery_out(manager, live),
        started_at=live.started_at,
    )


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
async def create_session(container: ContainerDep, body: CreateSessionRequest) -> SessionOut:
    live = await container.playback.create(
        body.source_id,
        body.file_index,
        position_seconds=body.position_seconds,
        delivery=body.delivery,
        profile=body.profile,
    )
    return to_out(container.playback, live)


@router.post("/sessions/{session_id}/switch-source", status_code=status.HTTP_201_CREATED)
async def switch_source(
    container: ContainerDep,
    session_id: SessionId,
    body: SwitchRequest,
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> SessionOut:
    """Opens another source at a position, as a new session beside the current one.

    The current session keeps playing. Swap to the new stream when it is ready, then
    stop the old session; if the new one fails, stop it and keep watching.
    """
    live = _live(container, session_id, _token(token, header))
    replacement = await container.playback.switch(
        live, body.source_id, body.file_index, body.position_seconds
    )
    return to_out(container.playback, replacement)


@router.get("/sessions/{session_id}/tracks")
async def tracks(
    container: ContainerDep,
    session_id: SessionId,
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> TracksOut:
    manager = container.playback
    live = _live(container, session_id, _token(token, header))
    info = live.info
    convertible = manager.transcoding_available()
    base = f"/api/v1/playback/sessions/{live.id}/subtitles"
    subtitles = [
        SubtitleTrack(
            id=s.id,
            kind="external",
            language=s.language,
            label=s.label,
            available=True,
            requires_conversion=False,
            url=f"{base}/{s.id}.vtt?token={live.token}",
            reason=None,
        )
        for s in live.subtitles
    ]
    if info:
        for ordinal, s in enumerate(info.subtitles):
            usable = s.text_based and convertible
            reason = None
            if not s.text_based:
                reason = "Image-based subtitles can't be shown in the browser."
            elif not convertible:
                reason = "Subtitles inside the file need conversion, which is turned off."
            subtitles.append(
                SubtitleTrack(
                    id=f"embedded-{ordinal}",
                    kind="embedded",
                    language=s.language,
                    label=s.title or s.language or f"Track {ordinal + 1}",
                    available=usable,
                    requires_conversion=True,
                    url=f"{base}/embedded/{ordinal}.vtt?token={live.token}" if usable else None,
                    reason=reason,
                )
            )
    direct = manager.direct_play(live)
    audio_count = len(info.audio) if info else 0
    return TracksOut(
        probe=live.probe_state,
        duration_seconds=info.duration if info else None,
        container=info.container if info else None,
        video=VideoTrack(**asdict(info.video)) if info and info.video else None,
        audio=[AudioTrack(**asdict(a)) for a in info.audio] if info else [],
        audio_switching=(
            "single" if audio_count <= 1 else "conversion" if convertible else "unavailable"
        ),
        subtitles=subtitles,
        direct_play=DirectPlayOut(mime=direct.mime, reason=direct.reason) if direct else None,
        conversion_available=convertible,
        qualities=(
            [QualityOut(id=p.id, label=p.label, height=p.height) for p in manager.profiles(live)]
            if convertible and info and info.video
            else []
        ),
    )


@router.get("/sessions/{session_id}/next-episode")
async def next_episode(
    container: ContainerDep,
    session_id: SessionId,
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> NextEpisodeOut | None:
    """The episode after this one, or null for a movie or a series finale."""
    live = _live(container, session_id, _token(token, header))
    found = await container.playback.next_episode(live)
    if found is None:
        return None
    return NextEpisodeOut(
        episode_id=found.episode_id,
        label=found.label,
        title=found.title,
        still_url=artwork_url(found.still_key),
        available=found.source_id is not None,
        source_id=found.source_id,
        source_name=found.source_name,
        file_index=found.file_index,
    )


@router.post("/sessions/{session_id}/delivery")
async def change_delivery(
    container: ContainerDep,
    session_id: SessionId,
    body: DeliveryRequest,
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> SessionOut:
    """Plays the file directly, or converts it to HLS with a quality and audio track."""
    live = _live(container, session_id, _token(token, header))
    await container.playback.set_delivery(live, body.mode, body.profile, body.audio_stream)
    return to_out(container.playback, live)


_PLAYLIST_HEADERS = {"Cache-Control": "no-store"}
_PLAYLIST_TYPE = "application/vnd.apple.mpegurl"


@router.get(
    "/sessions/{session_id}/master.m3u8",
    response_class=Response,
    responses={200: {"content": {_PLAYLIST_TYPE: {}}}},
)
async def master_playlist(
    container: ContainerDep,
    session_id: SessionId,
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> Response:
    live = _live(container, session_id, _token(token, header))
    text = container.playback.master_playlist(live)
    return Response(text, media_type=_PLAYLIST_TYPE, headers=_PLAYLIST_HEADERS)


@router.get(
    "/sessions/{session_id}/media.m3u8",
    response_class=Response,
    responses={200: {"content": {_PLAYLIST_TYPE: {}}}},
)
async def media_playlist(
    container: ContainerDep,
    session_id: SessionId,
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> Response:
    live = _live(container, session_id, _token(token, header))
    text = container.playback.media_playlist(live)
    return Response(text, media_type=_PLAYLIST_TYPE, headers=_PLAYLIST_HEADERS)


@router.get(
    "/sessions/{session_id}/segments/{segment_name}",
    response_class=FileResponse,
    responses={200: {"content": {"video/mp2t": {}}}},
)
async def segment(
    container: ContainerDep,
    session_id: SessionId,
    segment_name: Annotated[str, Path(pattern=r"^g\d{1,4}-\d{5}\.ts$")],
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> FileResponse:
    """A converted segment. Only names on the session's own grid are accepted."""
    live = _live(container, session_id, _token(token, header))
    path = await container.playback.segment(live, segment_name)
    return FileResponse(path, media_type="video/mp2t", headers={"Cache-Control": "no-store"})


@router.get(
    "/sessions/{session_id}/subtitles/embedded/{ordinal}.vtt",
    response_class=Response,
    responses={200: {"content": {"text/vtt": {}}}},
)
async def embedded_subtitle(
    container: ContainerDep,
    session_id: SessionId,
    ordinal: Annotated[int, Path(ge=0, le=63)],
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> Response:
    """Cues extracted so far. The list grows as conversion moves through the file."""
    live = _live(container, session_id, _token(token, header))
    text = container.playback.embedded_vtt(live, ordinal)
    return Response(
        text, media_type="text/vtt; charset=utf-8", headers={"Cache-Control": "no-store"}
    )


@router.get(
    "/sessions/{session_id}/subtitles/{subtitle_id}.vtt",
    response_class=Response,
    responses={200: {"content": {"text/vtt": {}}}},
)
async def subtitle(
    container: ContainerDep,
    session_id: SessionId,
    subtitle_id: Annotated[str, Path(pattern=r"^[0-9a-f]{12}$")],
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> Response:
    live = _live(container, session_id, _token(token, header))
    text = await container.playback.subtitle_vtt(live, subtitle_id)
    return Response(
        text, media_type="text/vtt; charset=utf-8", headers={"Cache-Control": "no-store"}
    )


@router.get("/sessions/{session_id}")
async def get_session(
    container: ContainerDep,
    session_id: SessionId,
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> SessionOut:
    return to_out(container.playback, _live(container, session_id, _token(token, header)))


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def stop_session(
    container: ContainerDep,
    session_id: SessionId,
    token: TokenQuery = None,
    header: TokenHeader = None,
    delete_data: bool = False,
) -> None:
    """Stops playback. Cached data stays unless `delete_data=true`."""
    live = _live(container, session_id, _token(token, header))
    await container.playback.close(live, delete_data=delete_data)


@router.post("/sessions/{session_id}/seek", status_code=status.HTTP_204_NO_CONTENT)
async def seek(
    container: ContainerDep,
    session_id: SessionId,
    body: SeekRequest,
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> None:
    live = _live(container, session_id, _token(token, header))
    await container.playback.seek(live, body.position_seconds)


@router.post("/sessions/{session_id}/progress")
async def report_progress(
    container: ContainerDep,
    session_id: SessionId,
    body: ProgressRequest,
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> ProgressResponse:
    live = _live(container, session_id, _token(token, header))
    watched = await container.playback.report_progress(
        live, body.position_seconds, body.duration_seconds
    )
    return ProgressResponse(is_watched=watched)


def _headers(live: LiveSession, length: int) -> dict[str, str]:
    return {
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
        "Content-Type": live.format.content_type,
        "Content-Disposition": f'inline; filename="media.{live.format.extension}"',
        "Cache-Control": "no-store",
        "ETag": f'"{live.source_id}-{live.file_index}"',
    }


@router.get("/sessions/{session_id}/stream", operation_id="stream_media")
@router.head("/sessions/{session_id}/stream", operation_id="stream_media_head")
async def stream(
    container: ContainerDep,
    request: Request,
    session_id: SessionId,
    token: TokenQuery = None,
    header: TokenHeader = None,
) -> Response:
    """Serves the file with HTTP range support, pulling pieces on demand."""
    manager = container.playback
    live = _live(container, session_id, _token(token, header))
    size = live.size
    etag = f'"{live.source_id}-{live.file_index}"'

    try:
        requested = parse_range(request.headers.get("range"), size)
    except UnsatisfiableRange:
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
        )
    if_range = request.headers.get("if-range")
    if requested is not None and if_range is not None and if_range != etag:
        requested = None  # the client's copy is stale, so send the whole file

    limit = container.settings.playback_max_range_mib * 1024 * 1024
    served = clamp(requested, limit) if requested else ByteRange(0, size - 1)
    headers = _headers(live, served.length)
    code = status.HTTP_206_PARTIAL_CONTENT if requested else status.HTTP_200_OK
    if requested:
        headers["Content-Range"] = f"bytes {served.start}-{served.end}/{size}"

    if request.method == "HEAD" or size == 0:
        return Response(status_code=code, headers=headers)

    await manager.on_read(live, served.start)
    timeout = container.settings.playback_read_timeout_seconds
    try:
        first = await live.reader.read(served.start, min(CHUNK_BYTES, served.length), timeout)
    except ReadTimeoutError as exc:
        raise AppError("stream_stalled", exc.message, 503, {"Retry-After": "2"}) from exc
    except TorrentEngineError as exc:
        raise AppError(exc.code, exc.message, 503) from exc

    async def body() -> AsyncIterator[bytes]:
        live.stream_opened()
        position = served.start + len(first)
        try:
            yield first
            # Each chunk is read only after the previous one was sent, so a slow client
            # slows the reads: the ASGI server applies backpressure on `send`.
            while position <= served.end and not live.closing:
                length = min(CHUNK_BYTES, served.end - position + 1)
                try:
                    chunk = await live.reader.read(position, length, timeout)
                except TorrentEngineError:
                    log.info("stream_interrupted", session_id=live.id)
                    return  # the client sees a short body and asks again
                if not chunk:
                    return
                live.touch()
                position += len(chunk)
                yield chunk
        finally:
            live.stream_closed()

    return StreamingResponse(body(), status_code=code, headers=headers)
