"""The mapping dropdown keeps up with Home Assistant, without ever changing which sensors are in use."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from heat_pump_pilot.api.app import create_app
from heat_pump_pilot.config import DataMode, Settings
from heat_pump_pilot.integrations.homeassistant.client import HAState
from heat_pump_pilot.integrations.homeassistant.providers import HATelemetryProvider
from heat_pump_pilot.service import build_platform

EBUS = "sensor.vaillant_arotherm_heat_pump_"


def _temp(eid, value="31.5", platform="mqtt"):
    return HAState(eid, value, {"unit_of_measurement": "°C", "device_class": "temperature"}, platform=platform)


class Home:
    def __init__(self, states):
        self.now, self.down = states, False

    async def states(self):
        if self.down:
            raise OSError("Home Assistant is restarting")
        return list(self.now)

    states_with_registry = states

    async def config_entries(self):
        return []

    async def statistic_ids(self):
        return []


@pytest.fixture
def home(tmp_path):
    p = build_platform(Settings(data_mode=DataMode.SIMULATED, database_url=f"sqlite:///{tmp_path / 'c.sqlite'}", sim_days=1))
    asyncio.run(p.bootstrap())
    ha = Home([_temp("sensor.home_circuit_0_current_flow_temperature", platform="mypyllant"),
               _temp("sensor.home_outdoor_temperature", "7", "mypyllant"),
               HAState("sensor.odd_name", "unavailable", {}, platform="mqtt")])
    p.telemetry = HATelemetryProvider(ha)
    p.capability_report = asyncio.run(p.telemetry.discover())
    return p, ha, TestClient(create_app(p.settings, p))


def _row(view, signal):
    return next(r for r in view["signals"] if r["signal"] == signal)


def _in_use(p):
    return {m.signal: (m.entity_id, m.unit_scale) for m in p.telemetry.mapping}


def test_sensor_added_later_is_offered_and_nothing_in_use_changes(home):
    p, ha, web = home
    before, report = _in_use(p), p.capability_report
    # the outdoor one matches as well as the sensor in use and comes first, so a new discovery would switch to it
    ha.now = [_temp(EBUS + "outdoor_temperature", "6"), _temp(EBUS + "return_temperature")] + ha.now
    for _ in range(2):
        view = web.get("/api/mapping").json()
    row = _row(view, "return_temperature")
    assert EBUS + "return_temperature" in [c[0] for c in row["candidates"]] and row["source"] is None
    assert _row(view, "outdoor_temperature")["source"] == "sensor.home_outdoor_temperature"
    assert _in_use(p) == before and p.capability_report is report
    # choosing it changes that one signal only
    view = web.put("/api/mapping/return_temperature", json={"entity_id": EBUS + "return_temperature"}).json()
    row = _row(view, "return_temperature")
    assert row["source"] == EBUS + "return_temperature" and row["overridden"]
    after = _in_use(p)
    assert {k: v for k, v in after.items() if k != "return_temperature"} == before
    assert after["return_temperature"] == (EBUS + "return_temperature", 1.0)


def test_last_list_is_kept_while_home_assistant_is_down(home):
    p, ha, web = home
    first = web.get("/api/mapping").json()
    ha.down = True
    r = web.get("/api/mapping")
    assert r.status_code == 200 and r.json() == first


def test_sensor_whose_unit_arrives_later_can_be_chosen(home):
    p, ha, web = home
    assert web.put("/api/mapping/hp_electrical_power", json={"entity_id": "sensor.odd_name"}).status_code == 400
    ha.now = ha.now[:-1] + [HAState("sensor.odd_name", "342", {"unit_of_measurement": "W", "device_class": "power"}, platform="mqtt")]
    assert web.put("/api/mapping/hp_electrical_power", json={"entity_id": "sensor.odd_name"}).status_code == 200
    assert _in_use(p)["hp_electrical_power"] == ("sensor.odd_name", 0.001)
    assert web.put("/api/mapping/hp_electrical_power", json={"entity_id": "sensor.not_there"}).status_code == 400
