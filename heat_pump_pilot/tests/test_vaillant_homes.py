"""Homes and integration settings differ: the right Vaillant sensors must be found in all of them."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from heat_pump_pilot.config import DataMode, Settings
from heat_pump_pilot.db import session_scope
from heat_pump_pilot.domain import Measurement, Provenance, Quality, Signal
from heat_pump_pilot.integrations.homeassistant.client import HAState
from heat_pump_pilot.integrations.homeassistant.discovery import discover_capabilities
from heat_pump_pilot.integrations.homeassistant.providers import MappedSignal, mapping_from_report
from heat_pump_pilot.model import fit_daily_balance, fit_rc_model
from heat_pump_pilot.service import build_platform
from heat_pump_pilot.service import repository as repo

KINDS = {"Consumed Electrical Energy": "ELEC", "Earned Environment Energy": "ENV", "Heat Generated": "HEAT"}
WANT = {("Consumed Electrical Energy", "Heating"): Signal.HP_ELEC_HEATING_KWH, ("Consumed Electrical Energy", "Domestic Hot Water"): Signal.HP_ELEC_DHW_KWH,
        ("Earned Environment Energy", "Heating"): Signal.HP_ENV_HEATING_KWH, ("Earned Environment Energy", "Domestic Hot Water"): Signal.HP_ENV_DHW_KWH,
        ("Heat Generated", "Heating"): Signal.HP_HEAT_HEATING_KWH, ("Heat Generated", "Domestic Hot Water"): Signal.HP_HEAT_DHW_KWH}


def _device(n: int, product: str, kinds=tuple(KINDS), modes=("Domestic Hot Water", "Heating"), rename=None) -> list[HAState]:
    out = []
    for i, (k, mode) in enumerate((k, mode) for k in kinds for mode in modes):
        name = f"{k} {mode}"
        eid = f"sensor.{rename}_{i}x" if rename else f"sensor.home_device_{n}_{product}_{name}".lower().replace(" ", "_")
        out.append(HAState(eid, "1000", {"unit_of_measurement": "Wh", "device_class": "energy", "friendly_name": f"Home Device {n} {product} {name}"},
                           platform="mypyllant", original_name=name, unique_id=f"mypyllant_sys_dev{n}_{i}_{n}"))
    return out


def _check(states, device):
    mapped = {m.signal: m.entity_id for m in mapping_from_report(discover_capabilities(states))}
    for s in device:
        for (k, mode), sig in WANT.items():
            if s.original_name == f"{k} {mode}":
                assert mapped.get(sig) == s.entity_id, sig


@pytest.mark.parametrize("modes", [("Domestic Hot Water", "Heating"), ("Cooling", "Domestic Hot Water", "Heating"), ("Heating",)])
def test_with_and_without_cooling_or_hot_water(modes):
    pump = _device(0, "arotherm_plus", modes=modes)
    _check(pump, pump)


@pytest.mark.parametrize("pump_first", [True, False])
@pytest.mark.parametrize("other", ["hydraulic_station", "ecotec_plus", "some_new_indoor_box"])
def test_heat_pump_is_told_apart_from_other_devices(other, pump_first):
    a, b = (0, 1) if pump_first else (1, 0)
    pump, extra = _device(a, "flexotherm"), _device(b, other, kinds=("Consumed Electrical Energy",))
    _check(extra + pump, pump)


def test_entities_renamed_by_their_owner():
    pump = _device(0, "arotherm_plus", rename="utility_room_thing")
    _check(pump, pump)


def test_disabled_energy_sensors_are_explained():
    states = _device(0, "arotherm_plus")
    states[-1].disabled = True
    assert any("hp_heat_heating_kwh" in w and "enable them again" in w for w in discover_capabilities(states).warnings)


def test_an_air_conditioner_is_not_the_heat_pump():
    aircon = HAState("binary_sensor.bedroom_aircon_bedroom_compressor_demand", "off", {}, platform="esphome")
    pump = HAState("binary_sensor.heat_pump_compressor", "on", {}, platform="esphome")
    sources = lambda states: {c.signal: c.source_ref for c in discover_capabilities(states).capabilities}  # noqa: E731
    assert sources([aircon])[Signal.HP_COMPRESSOR_ON] is None
    assert sources([aircon, pump])[Signal.HP_COMPRESSOR_ON] == pump.entity_id


def _steady_house(days: int, ua=0.23, gain=1.1, seed=1):
    """A house held near 19 °C and read to 0.1 °C, as a modulating heat pump keeps it."""
    rng = np.random.default_rng(seed)
    t_out = np.repeat(rng.uniform(1, 11, days), 48) + 2 * np.sin(np.arange(days * 48) * np.pi / 24)
    t_in = np.round(19 + 0.3 * np.sin(np.arange(days * 48) / 37) + rng.normal(0, 0.1, days * 48), 1)
    q = np.clip(np.repeat((ua * (19 - t_out.reshape(days, 48).mean(axis=1)) - gain) * rng.normal(1, 0.05, days), 48), 0, None)
    return t_in, t_out, q


def test_steady_house_is_measured_from_daily_balances():
    t_in, t_out, q = _steady_house(30)
    assert not (fit_rc_model(t_in, t_out, q).r2 >= 0.2)  # nothing to learn from half-hourly temperature changes
    day = lambda x: x.reshape(30, 48).mean(axis=1)  # noqa: E731
    fit = fit_daily_balance(day(t_in) - day(t_out), day(q))
    assert fit.ua_w_per_k == pytest.approx(230, rel=0.1) and fit.ua_ci_low < 230 < fit.ua_ci_high and fit.confidence > 0.5


def test_too_few_or_identical_days_give_no_answer():
    assert fit_daily_balance(np.linspace(5, 15, 6), np.linspace(1, 3, 6)) is None
    assert fit_daily_balance(np.full(20, 10.0), np.full(20, 1.5)) is None


def _store(p, s, sig, start, values, step=timedelta(minutes=30), ref="x"):
    repo.upsert_measurements(s, p.property_id, [Measurement(signal=sig, ts=start + i * step, value=float(v), quality=Quality.SENSOR,
                                                            provenance=Provenance.HOME_ASSISTANT, source_ref=ref) for i, v in enumerate(values)])


def test_house_model_reports_a_steady_house_and_warns_when_energy_stops(tmp_path):
    p = build_platform(Settings(data_mode=DataMode.SIMULATED, database_url=f"sqlite:///{tmp_path / 's.sqlite'}", sim_days=0))
    asyncio.run(p.bootstrap(0))
    days, now = 30, datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    p.clock = type("C", (), {"now": lambda self: now})()
    start = datetime(2026, 11, 22, tzinfo=timezone.utc)
    t_in, t_out, q = _steady_house(days)
    with session_scope(p.settings.database_url) as s:
        s.query(repo.m.SensorMeasurement).delete()
        # the room sensor stores nothing for hours at a time, because its value holds
        _store(p, s, Signal.INDOOR_TEMPERATURE, start, t_in[::10], timedelta(hours=5))
        _store(p, s, Signal.OUTDOOR_TEMPERATURE, start, t_out)
        _store(p, s, Signal.HP_HEAT_HEATING_KWH, start, np.concatenate([[0], np.cumsum(q[::2])]), timedelta(hours=1), "sensor.h#hourly")
    with session_scope(p.settings.database_url) as s:
        p._memo.clear()
        est = p.thermal_estimate(s, now=now)
        assert est["status"] == "ok" and est["model_type"] == "daily_balance", est
        assert est["heat_loss_w_per_k"] == pytest.approx(230, rel=0.12) and est["capacity_kwh_per_k"] is None
        p.telemetry.mapping = [MappedSignal(Signal.HP_HEAT_HEATING_KWH, "sensor.h", 0.001, Quality.SENSOR, Provenance.HOME_ASSISTANT, "mypyllant:h")]
        assert p._energy_feed_warnings(s, now) == []
        assert "Seconds between energy data updates" in p._energy_feed_warnings(s, now + timedelta(days=3))[0]
        assert p._energy_feed_warnings(s, now + timedelta(days=3)) == p._energy_feed_warnings(s, now + timedelta(days=4))


@pytest.mark.parametrize("hourly", [None, "mypyllant:h"])
def test_a_new_install_is_told_when_energy_never_arrives(tmp_path, hourly):
    p = build_platform(Settings(data_mode=DataMode.SIMULATED, database_url=f"sqlite:///{tmp_path / 'n.sqlite'}", sim_days=0))
    asyncio.run(p.bootstrap(0))
    now = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    sig = Signal.HP_ELEC_HEATING_KWH
    with session_scope(p.settings.database_url) as s:
        s.query(repo.m.SensorMeasurement).delete()
        p.telemetry.mapping = [MappedSignal(Signal.INDOOR_TEMPERATURE, "sensor.t", 1, Quality.SENSOR, Provenance.VAILLANT_MYPYLLANT)]
        assert p._energy_feed_warnings(s, now) == []
        p.telemetry.mapping = [MappedSignal(sig, "sensor.e", 0.001, Quality.SENSOR, Provenance.VAILLANT_MYPYLLANT, hourly)]
        assert "once per night" in p._energy_feed_warnings(s, now)[0]
        if hourly is None:  # the sensors exist and report, but only ever zero
            _store(p, s, sig, now - timedelta(hours=5), [0] * 10)
            s.flush()
            assert "once per night" in p._energy_feed_warnings(s, now)[0]
        _store(p, s, sig, now - timedelta(hours=3), [1, 2], timedelta(hours=1), "y")
        s.flush()
        assert p._energy_feed_warnings(s, now) == []


def test_overview_carries_the_rough_estimate_note_and_the_hours_covered(tmp_path):
    p = build_platform(Settings(data_mode=DataMode.SIMULATED, database_url=f"sqlite:///{tmp_path / 'o.sqlite'}", sim_days=12))
    asyncio.run(p.bootstrap())
    real = p.thermal_estimate
    p.thermal_estimate = lambda s, **kw: {**real(s, **kw), "capacity_kwh_per_k": None, "time_constant_h": None}
    p._memo.clear()
    plan = p.overview()["plan"]
    assert plan["status"] == "model_based", plan
    assert plan["storage_learned"] is False and plan["horizon_hours"] > 24 and plan["reason"].startswith("Rough estimate")
