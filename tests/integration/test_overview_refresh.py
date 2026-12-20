"""Concurrent overview publishers share a PostgreSQL lock across connections."""

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import dispose_engines
from app.storage import get_storage
from app.storage.base import NamespaceStorage
from app.storage.keys import SITE_NAMESPACE
from app.tiles import basemap


@pytest.mark.asyncio
@pytest.mark.parametrize(("leading", "following"), [("A", "C"), ("C", "A")])
async def test_refresh_reuses_previous_archive_during_another_refresh(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, leading: str, following: str
) -> None:
    settings = get_settings()
    storage = get_storage(settings)
    site = storage.namespace(SITE_NAMESPACE)

    def extract(source: str, output: Path, settings: Settings, *, max_zoom: int) -> None:
        output.write_bytes(source.encode())

    monkeypatch.setattr(basemap, "extract", extract)
    paused = asyncio.Event()
    resume = asyncio.Event()
    upload = basemap.upload_archive
    delete = storage.delete

    async def pause_after_upload(namespace: NamespaceStorage, path: str, file: Path) -> None:
        await upload(namespace, path, file)
        if path == first.path:
            paused.set()
            await resume.wait()

    async def pause_before_delete(key: str) -> None:
        if key == site.key(first.path):
            paused.set()
            await resume.wait()
        await delete(key)

    try:
        first = await basemap.refresh_overview(storage, settings, source="A")
        second = await basemap.refresh_overview(storage, settings, source="B")
        assert second.previous == first.path
        # Pause either the rebuild of A just after upload or C just before it retires A.
        if leading == "A":
            monkeypatch.setattr(basemap, "upload_archive", pause_after_upload)
        else:
            monkeypatch.setattr(storage, "delete", pause_before_delete)

        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            leader = group.create_task(basemap.refresh_overview(storage, settings, source=leading))
            await paused.wait()
            follower = group.create_task(
                basemap.refresh_overview(storage, settings, source=following)
            )
            # Without the lock the second refresh finishes while the first is paused.
            waiting = text(
                "SELECT EXISTS (SELECT FROM pg_locks WHERE locktype = 'advisory' "
                "AND classid = hashtext('theold.town')::oid AND objid = hashtext('overview')::oid "
                "AND NOT granted AND database = (SELECT oid FROM pg_database "
                "WHERE datname = current_database()))"
            )
            while not follower.done() and not await db_session.scalar(waiting):
                await asyncio.sleep(0.01)
            resume.set()

        current = await basemap.current_overview(storage)
        assert current is not None and current.previous is not None
        assert await site.exists(current.path)
        assert await site.exists(current.previous)
        assert current == follower.result()
        assert current.previous == leader.result().path
        assert first.path in (current.path, current.previous)
        assert not await site.exists(second.path)
    finally:
        await dispose_engines()
