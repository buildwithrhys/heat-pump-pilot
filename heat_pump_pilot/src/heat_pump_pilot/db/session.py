from __future__ import annotations

import logging
import shutil
from contextlib import contextmanager
from datetime import timezone
from functools import lru_cache
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ..config import get_settings
from .models import Base

log = logging.getLogger("heat_pump_pilot.db")


@lru_cache
def get_engine(url: str | None = None) -> Engine:
    url = url or get_settings().database_url
    kwargs = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, future=True, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_connection, _record):  # pragma: no cover
            cur = dbapi_connection.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    return engine


@lru_cache
def get_session_factory(url: str | None = None) -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(url), expire_on_commit=False, future=True)


FORECASTS_TRIMMED = 1  # user_version once the forecast tables hold only the newest forecast


def init_db(url: str | None = None) -> None:
    engine = get_engine(url)
    dropped = _drop_piled_up_forecasts(engine)
    Base.metadata.create_all(engine)
    if dropped:
        _shrink(engine)


def _drop_piled_up_forecasts(engine: Engine) -> bool:
    """One-off, before 0.11.0: every collection kept its own full copy of the forecasts, millions of rows within
    weeks. Only the newest is ever read and the next collection fetches it again, so the tables are dropped whole,
    which takes seconds where deleting row by row takes a small computer many minutes."""
    if engine.dialect.name != "sqlite":
        return False
    with engine.begin() as c:
        if c.exec_driver_sql("PRAGMA user_version").scalar() >= FORECASTS_TRIMMED:
            return False
        had = {r[0] for r in c.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")} & {"weather_forecast", "solar_forecast"}
        for table in sorted(had):
            c.exec_driver_sql(f"DROP TABLE {table}")
        c.exec_driver_sql(f"PRAGMA user_version = {FORECASTS_TRIMMED}")
    return bool(had)


def _shrink(engine: Engine) -> None:
    """Give the freed space back to the disk, and to Home Assistant's backups. Not needed to run, so never fatal."""
    path = Path(engine.url.database or "")
    try:
        before = path.stat().st_size
        if shutil.disk_usage(path.parent).free < before:
            log.warning("not enough free disk space to shrink the database; it will reuse the space instead")
            return
        raw = engine.raw_connection()
        try:
            raw.driver_connection.isolation_level = None
            raw.driver_connection.execute("VACUUM")
            raw.driver_connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            raw.invalidate()
        log.info("database shrunk from %.0f MB to %.0f MB", before / 1e6, path.stat().st_size / 1e6)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not shrink the database: %s", exc)


@contextmanager
def session_scope(url: str | None = None) -> Iterator[Session]:
    session = get_session_factory(url)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def as_utc(dt):
    """SQLite drops tzinfo; re-attach UTC when reading back."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
