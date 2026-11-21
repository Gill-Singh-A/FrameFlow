from __future__ import annotations

import shutil

from fastapi import APIRouter

from app.api.deps import ContainerDep, SessionDep
from app.schemas.system import (
    ConversionInfo,
    ProviderInfo,
    SettingsPatch,
    SettingsResponse,
    TorrentEngineInfo,
    TorrentSearchInfo,
)
from app.services import app_settings

router = APIRouter(prefix="/settings", tags=["settings"])


def _auto_source(preferences: dict[str, object], config_default: bool, any_provider: bool) -> bool:
    pref = preferences[app_settings.AUTO_SOURCE_ENABLED]
    if isinstance(pref, bool):
        return pref and any_provider
    return config_default and any_provider


async def _read(container: ContainerDep, session: SessionDep) -> SettingsResponse:
    preferences = await app_settings.get_preferences(session)
    engine = await container.engine_torrent.diagnostics()
    config = container.settings
    any_search_provider = len(container.torrent_search.providers) > 0
    return SettingsResponse(
        featured_enabled=bool(preferences[app_settings.FEATURED_ENABLED]),
        next_episode_countdown_seconds=_countdown(preferences),
        metadata_providers=[
            ProviderInfo(
                id=p.provider_id,
                display_name=p.display_name,
                configured=p.configured,
                attribution=p.attribution,
                media_types=sorted(p.supported_types),
            )
            for p in container.registry.all
        ],
        torrent_engine=TorrentEngineInfo(
            version=engine.version,
            running=engine.running,
            listening=engine.listening,
            listen_port=engine.listen_port,
            active_torrents=engine.active_torrents,
            max_active_sessions=config.torrent_max_active_sessions,
            dht_enabled=config.torrent_enable_dht,
            pex_enabled=config.torrent_enable_pex,
        ),
        conversion=ConversionInfo(
            enabled=config.transcode_enabled,
            ffmpeg_found=shutil.which(config.ffmpeg_path) is not None,
            default_profile=config.transcode_default_profile,
            max_profile=config.transcode_max_profile,
            max_sessions=config.transcode_max_sessions,
        ),
        torrent_search=TorrentSearchInfo(
            any_enabled=any_search_provider,
            auto_source_enabled=_auto_source(
                preferences, config.torrent_search_auto_source, any_search_provider
            ),
        ),
    )


def _countdown(preferences: dict[str, object]) -> int:
    value = preferences[app_settings.NEXT_EPISODE_COUNTDOWN]
    return value if isinstance(value, int) and 0 <= value <= 60 else 10


@router.get("")
async def read_settings(container: ContainerDep, session: SessionDep) -> SettingsResponse:
    return await _read(container, session)


@router.patch("")
async def update_settings(
    container: ContainerDep, session: SessionDep, body: SettingsPatch
) -> SettingsResponse:
    if body.featured_enabled is not None:
        await app_settings.set_preference(
            session, app_settings.FEATURED_ENABLED, body.featured_enabled
        )
    if body.next_episode_countdown_seconds is not None:
        await app_settings.set_preference(
            session, app_settings.NEXT_EPISODE_COUNTDOWN, body.next_episode_countdown_seconds
        )
    if body.auto_source_enabled is not None:
        await app_settings.set_preference(
            session, app_settings.AUTO_SOURCE_ENABLED, body.auto_source_enabled
        )
    return await _read(container, session)
