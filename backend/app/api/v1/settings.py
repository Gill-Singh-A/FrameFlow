from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import ContainerDep, SessionDep
from app.schemas.system import (
    ProviderInfo,
    SettingsPatch,
    SettingsResponse,
    TorrentEngineInfo,
)
from app.services import app_settings

router = APIRouter(prefix="/settings", tags=["settings"])


async def _read(container: ContainerDep, session: SessionDep) -> SettingsResponse:
    preferences = await app_settings.get_preferences(session)
    engine = await container.engine_torrent.diagnostics()
    config = container.settings
    return SettingsResponse(
        featured_enabled=bool(preferences[app_settings.FEATURED_ENABLED]),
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
    )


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
    return await _read(container, session)
