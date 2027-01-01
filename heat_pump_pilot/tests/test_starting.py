"""The dashboard is served while the history is still being read, and says it is starting."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from heat_pump_pilot.api import create_app
from heat_pump_pilot.config import DataMode, OperatingMode, Settings


def test_serves_while_starting_and_recovers_from_a_failed_start(tmp_path, monkeypatch):
    settings = Settings(data_mode=DataMode.HOME_ASSISTANT, database_url=f"sqlite:///{tmp_path / 'a.sqlite'}", data_dir=tmp_path)
    tries = []
    real_sleep = asyncio.sleep
    monkeypatch.setattr("heat_pump_pilot.api.app.asyncio.sleep", lambda s: real_sleep(0.01))

    async def bootstrap():
        tries.append(1)
        p.property_id = 1  # known early in the real one too, long before it is ready
        if len(tries) == 1:
            raise RuntimeError("Home Assistant is not answering yet")
        await real_sleep(0.6)

    async def release(reason):
        pass

    p = SimpleNamespace(property_id=None, settings=settings, bootstrap=bootstrap, release_control=release, control_status=lambda: {"configured": False}, clock=None)
    with TestClient(create_app(settings, p)) as c:
        assert c.get("/api/health").json()["status"] == "starting"
        assert c.get("/api/control-status").status_code == 503
        for _ in range(100):
            if c.get("/api/health").json()["status"] == "ok":
                break
            time.sleep(0.05)
        assert c.get("/api/health").json()["operating_mode"] == OperatingMode.MONITOR.value
        assert c.get("/api/control-status").status_code == 200 and len(tries) == 2
