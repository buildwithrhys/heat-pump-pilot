"""Runtime settings: persistence, validation, control gate, migration, API."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from heat_pump_pilot.api import create_app
from heat_pump_pilot.config import DataMode, OperatingMode, Settings
from heat_pump_pilot.service import build_platform
from heat_pump_pilot.service.settings_store import SettingsError, SettingsStore


def test_defaults_and_persistence(tmp_path: Path):
    st = SettingsStore.load(tmp_path)
    assert st.values["gas_price_p_per_kwh"] == 10.96 and st.values["gas_tariff"] == "flexible" and st.values["operating_mode"] == "monitor"
    s = Settings(data_mode=DataMode.SIMULATED)
    st.update({"gas_price_p_per_kwh": 7.5, "boiler_efficiency": 0.9}, s)
    assert s.gas_price_p_per_kwh == 7.5 and s.boiler_efficiency == 0.9
    again = SettingsStore.load(tmp_path)
    assert again.values["gas_price_p_per_kwh"] == 7.5


def test_validation_ranges(tmp_path: Path):
    st = SettingsStore.load(tmp_path)
    s = Settings(data_mode=DataMode.SIMULATED)
    for bad in ({"boiler_efficiency": 1.2}, {"control_max_offset_c": 2.5}, {"operating_mode": "turbo"}, {"nonsense": 1}):
        with pytest.raises(SettingsError):
            st.update(bad, s)


def test_controlling_mode_needs_the_gate(tmp_path: Path):
    st = SettingsStore.load(tmp_path)
    s = Settings(data_mode=DataMode.SIMULATED)
    with pytest.raises(SettingsError):
        st.update({"operating_mode": "balanced"}, s)
    st.update({"control_enabled": True, "control_climate_entity": "climate.x"}, s)
    st.update({"operating_mode": "balanced"}, s)
    assert s.operating_mode == OperatingMode.BALANCED and s.control_enabled and s.control_climate_entity == "climate.x"
    assert st.reset("operating_mode", s)["operating_mode"] == "monitor"


def test_migration_from_options_once(tmp_path: Path):
    opts = tmp_path / "options.json"
    opts.write_text(json.dumps({"operating_mode": "shadow", "gas_price_p_per_kwh": 5.5, "boiler_efficiency": 0.8,
                                "control_max_offset_c": 1.5, "data_mode": "home_assistant"}))
    st = SettingsStore.load(tmp_path, opts)
    assert {k: st.values[k] for k in ("operating_mode", "gas_price_p_per_kwh", "boiler_efficiency", "control_max_offset_c")} == {
        "operating_mode": "shadow", "gas_price_p_per_kwh": 5.5, "boiler_efficiency": 0.8, "control_max_offset_c": 1.5}
    assert st.migrated_from_options and st.values["gas_tariff"] == "own"
    s = Settings(data_mode=DataMode.SIMULATED)
    st.update({"gas_price_p_per_kwh": 9.0}, s)
    again = SettingsStore.load(tmp_path, opts)
    assert again.values["gas_price_p_per_kwh"] == 9.0  # not re-migrated


def test_api_settings_round_trip_and_gate(tmp_path: Path):
    settings = Settings(data_mode=DataMode.SIMULATED, database_url=f"sqlite:///{tmp_path / 'a.sqlite'}", sim_days=2, data_dir=tmp_path)
    p = build_platform(settings)
    asyncio.run(p.bootstrap(0))
    app = create_app(settings, platform=p, poll=False)
    with TestClient(app) as c:
        d = c.get("/api/settings").json()
        assert d["values"]["operating_mode"] == "monitor" and d["gate"]["control_possible"] is False
        assert d["fields"]["boiler_efficiency"]["min"] == 0.5
        r = c.put("/api/settings", json={"gas_price_p_per_kwh": 7.0, "gas_tariff": "own", "operating_mode": "shadow"})
        assert r.status_code == 200 and r.json()["effective"]["operating_mode"] == "shadow"
        assert c.get("/api/health").json()["operating_mode"] == "shadow"
        assert c.put("/api/settings", json={"operating_mode": "balanced"}).status_code == 400  # gate off
        assert c.put("/api/settings", json={"boiler_efficiency": 3}).status_code == 400
        r = c.post("/api/settings/reset?key=gas_price_p_per_kwh")
        assert r.json()["values"]["gas_price_p_per_kwh"] == 10.96
        assert c.get("/api/overview").json()["today"]["gas_equivalent"]["price_p_per_kwh"] == 10.96


def test_addon_env_no_longer_carries_runtime_options():
    from heat_pump_pilot.addon import env_from_options

    env = env_from_options({"operating_mode": "shadow", "gas_price_p_per_kwh": 5.5, "control_enabled": True, "control_climate_entity": "climate.x"}, "tok")
    assert "HEAT_PUMP_PILOT_OPERATING_MODE" not in env and "HEAT_PUMP_PILOT_GAS_PRICE_P_PER_KWH" not in env
    assert "HEAT_PUMP_PILOT_CONTROL_ENABLED" not in env and env["HEAT_PUMP_PILOT_DATA_MODE"] == "home_assistant"


@pytest.mark.parametrize("old, design, kw", [
    ({"survey_heat_loss_kw": 6.56, "survey_outdoor_c": -3.6}, -3.6, 6.56),
    ({"survey_heat_loss_kw": 6.56, "survey_outdoor_c": -3.6, "design_outdoor_c": -3.6}, -3.6, 6.56),
    ({"survey_heat_loss_kw": 7.2, "survey_outdoor_c": -3, "design_outdoor_c": -5}, -5, 7.8),
    ({"survey_heat_loss_kw": 6.0, "design_outdoor_c": -2}, -2, 6.0),
])
def test_two_outdoor_temperatures_become_one(tmp_path, old, design, kw):
    (tmp_path / "settings.json").write_text(json.dumps({**old, "gas_tariff": "flexible"}))
    v = SettingsStore.load(tmp_path).values
    assert (v["design_outdoor_c"], v["survey_heat_loss_kw"]) == (design, kw) and "survey_outdoor_c" not in v
