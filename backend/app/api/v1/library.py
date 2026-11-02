from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import SessionDep
from app.schemas.catalog import Card
from app.services import catalog, library

router = APIRouter(prefix="/library", tags=["library"])


@router.get("/continue-watching")
async def continue_watching(session: SessionDep) -> list[Card]:
    my_list = await library.my_list_ids(session)
    rows = await library.continue_watching(session)
    return [catalog.to_card(item, my_list, progress) for item, progress in rows]


@router.get("/recently-added")
async def recently_added(session: SessionDep) -> list[Card]:
    my_list = await library.my_list_ids(session)
    return catalog.to_cards(await library.recently_added(session), my_list)


@router.get("/my-list")
async def my_list(session: SessionDep) -> list[Card]:
    ids = await library.my_list_ids(session)
    return catalog.to_cards(await library.my_list_items(session), ids)
