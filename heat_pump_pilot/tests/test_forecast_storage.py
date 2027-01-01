"""Forecasts are replaced at each collection, and the pile older releases left behind is cleared once."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from heat_pump_pilot.db import models as m
from heat_pump_pilot.db import session_scope
from heat_pump_pilot.db.session import init_db
from heat_pump_pilot.domain import SolarPoint, WeatherPoint
from heat_pump_pilot.domain.quality import Provenance
from heat_pump_pilot.service import repository as repo

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)


def points(issued, n=4):
    return ([WeatherPoint(issued_at=issued, valid_at=NOW + timedelta(hours=i), temperature_c=float(i), provenance=Provenance.OPEN_METEO) for i in range(n)],
            [SolarPoint(issued_at=issued, period_start=NOW + timedelta(hours=i), pv_estimate_kw=float(i), provenance=Provenance.OPEN_METEO) for i in range(n)])


def test_only_the_newest_forecast_is_kept(tmp_path):
    url = f"sqlite:///{tmp_path / 'f.sqlite'}"
    init_db(url)
    with session_scope(url) as s:
        pid = repo.ensure_property(s, "x", "Europe/London").id
        for k in range(3):
            wx, sol = points(NOW + timedelta(minutes=5 * k))
            assert repo.store_weather(s, pid, wx) == 4 and repo.store_solar(s, pid, sol) == 4
        assert repo.store_weather(s, pid, wx) == 0  # the same forecast again adds nothing
        assert repo.store_weather(s, pid, []) == 0 and repo.store_solar(s, pid, []) == 0  # a failed fetch keeps the last one
        assert s.query(m.WeatherForecast).count() == 4 and s.query(m.SolarForecast).count() == 4


def test_old_pile_is_cleared_once_and_other_history_is_kept(tmp_path):
    path = tmp_path / "old.sqlite"
    url = f"sqlite:///{path}"
    init_db(url)
    with session_scope(url) as s:
        pid = repo.ensure_property(s, "x", "Europe/London").id
        s.add_all([m.SolarForecast(property_id=pid, provenance="open_meteo", issued_at=NOW + timedelta(minutes=5 * k), period_start=NOW + timedelta(hours=i),
                                   period_minutes=30, pv_estimate_kw=1.0) for k in range(300) for i in range(48)])
    with sqlite3.connect(path) as c:
        c.execute("PRAGMA user_version = 0")  # as an older release left it
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = path.stat().st_size
    init_db(url)
    assert path.stat().st_size < before / 4
    with session_scope(url) as s:
        assert s.query(m.SolarForecast).count() == 0 and s.query(m.Property).count() == 1
        repo.store_solar(s, pid, points(NOW)[1])
    init_db(url)  # the next start leaves the current forecast alone
    with session_scope(url) as s:
        assert s.query(m.SolarForecast).count() == 4
