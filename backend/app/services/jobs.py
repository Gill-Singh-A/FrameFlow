"""Tracked in-process background work. Jobs survive only as records across a restart."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_logger
from app.db.models import Job
from app.domain.enums import JobKind, JobStatus

log = get_logger(__name__)

JobWork = Callable[[], Awaitable[str | None]]


class JobRunner:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions
        self._tasks: set[asyncio.Task[None]] = set()

    async def mark_interrupted(self) -> None:
        async with self.sessions() as session:
            await session.execute(
                update(Job)
                .where(Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]))
                .values(status=JobStatus.INTERRUPTED)
            )
            await session.commit()

    async def submit(self, kind: JobKind, subject_id: str, work: JobWork) -> str:
        async with self.sessions() as session:
            job = Job(kind=kind, status=JobStatus.PENDING, subject_id=subject_id)
            session.add(job)
            await session.commit()
            job_id = job.id
        task = asyncio.create_task(self._run(job_id, work))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job_id

    async def _run(self, job_id: str, work: JobWork) -> None:
        await self._update(job_id, status=JobStatus.RUNNING)
        try:
            summary = await work()
        except asyncio.CancelledError:
            await asyncio.shield(self._update(job_id, status=JobStatus.INTERRUPTED))
            raise
        except Exception as exc:  # noqa: BLE001  (a job failure must be recorded, not lost)
            log.warning("job_failed", job_id=job_id, error_type=type(exc).__name__)
            await self._update(
                job_id, status=JobStatus.FAILED, error_summary="The background task failed."
            )
        else:
            await self._update(
                job_id, status=JobStatus.SUCCEEDED, progress=1.0, error_summary=summary
            )

    async def _update(self, job_id: str, **values: object) -> None:
        async with self.sessions() as session:
            await session.execute(update(Job).where(Job.id == job_id).values(**values))
            await session.commit()

    async def wait_idle(self) -> None:
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def shutdown(self) -> None:
        for task in self._tasks:
            task.cancel()
        await self.wait_idle()
