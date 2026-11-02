"""Alembic runs synchronously; the async driver is swapped for the plain sqlite one."""

from __future__ import annotations

from sqlalchemy import create_engine, pool

from alembic import context
from app.db import models  # noqa: F401  (registers tables on Base.metadata)
from app.db.base import Base

config = context.config
url = (config.get_main_option("sqlalchemy.url") or "").replace("+aiosqlite", "")
if not url:
    from app.core.config import get_settings

    url = get_settings().resolved_database_url.replace("+aiosqlite", "")

connectable = create_engine(url, poolclass=pool.NullPool)
with connectable.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()
connectable.dispose()
