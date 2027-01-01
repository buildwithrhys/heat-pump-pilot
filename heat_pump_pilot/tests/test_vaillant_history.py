"""Learning from the energy Vaillant already holds, and from days the house warmed up or cooled down."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from heat_pump_pilot.config import DataMode, Settings
from heat_pump_pilot.db import models as m
from heat_pump_pilot.db import session_scope
from heat_pump_pilot.domain import Measurement, Provenance, Quality, Signal
from heat_pump_pilot.integrations.homeassistant.client import HAClient, HAState
from heat_pump_pilot.integrations.homeassistant.providers import HATelemetryProvider, MappedSignal
from heat_pump_pilot.model import fit_daily_balance
from heat_pump_pilot.service import build_platform
from heat_pump_pilot.service import repository as repo
from heat_pump_pilot.service.platform import why_history_failed

UA, C, GAIN = 0.19, 14.0, 0.5
NOW = datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc)


def house(days=45, seed=3):
    """Empty and cool for a fortnight, then warmed up: what a real house did in November 2026."""
    rng = np.random.default_rng(seed)
    t_out = rng.uniform(-1, 11, days)
    ends = np.concatenate([np.full(15, 15.0), [15.0, 19.0, 20.3, 21.0], np.full(days - 18, 21.5)])[: days + 1] + rng.normal(0, 0.15, days + 1)
    t_in, drift = (ends[1:] + ends[:-1]) / 2, np.diff(ends) / 24
    q = np.clip(UA * (t_in - t_out) + C * drift - GAIN + rng.normal(0, 0.15, days), 0.05, None)
    return t_in, t_out, q, drift, ends


def test_warming_up_shows_what_the_house_stores_and_is_not_counted_as_loss():
    t_in, t_out, q, drift, _ = house()
    fit = fit_daily_balance(t_in - t_out, q, None, drift)
    assert fit.ua_w_per_k == pytest.approx(190, rel=0.12) and fit.capacity_kwh_per_k == pytest.approx(C, rel=0.2)
    assert fit.ua_ci_low < 190 < fit.ua_ci_high and fit.confidence > 0.6


def test_a_steady_house_does_not_pretend_to_know_its_storage():
    rng = np.random.default_rng(5)
    t_out, drift = rng.uniform(0, 11, 30), rng.normal(0, 0.004, 30)
    fit = fit_daily_balance(21 - t_out, 0.2 * (21 - t_out) - 0.4 + rng.normal(0, 0.25, 30), None, drift)
    assert np.isnan(fit.capacity_kwh_per_k) and fit.ua_w_per_k == pytest.approx(200, rel=0.25)


def test_days_that_err_together_are_trusted_less():
    rng = np.random.default_rng(8)
    dt = rng.uniform(8, 20, 40)
    alone = fit_daily_balance(dt, 0.2 * dt + rng.normal(0, 0.3, 40))
    together = fit_daily_balance(dt, 0.2 * dt + 0.3 * np.sign(np.sin(np.arange(40) / 5)))
    assert together.confidence < alone.confidence


UUID, OTHER = "3870b446-5fae-5690-990f-6cd9bb91bd45", "11111111-2222-3333-4444-555555555555"


def export(first: date, kwh, system="home-1", uuid=UUID):
    buckets = [{"start_date": f"{first + timedelta(days=i)}T00:00:00+00:00", "value": float(v) * 1000} for i, v in enumerate(kwh)]
    return {"device": {"system_id": system, "device_uuid": uuid}, "data": [
        {"operation_mode": "HEATING", "energy_type": "HEAT_GENERATED", "data": buckets},
        {"operation_mode": "HEATING", "energy_type": "CONSUMED_ELECTRICAL_ENERGY", "data": buckets},
        {"operation_mode": "DOMESTIC_HOT_WATER", "energy_type": "HEAT_GENERATED", "data": buckets}]}


class Client:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    async def service_response(self, domain, service, data):
        self.calls.append((domain, service, data))
        if isinstance(self.answer, Exception):
            raise self.answer
        return {"export": self.answer}


def provider(answer):
    t = HATelemetryProvider(Client(answer), [MappedSignal(Signal.HP_HEAT_HEATING_KWH, "sensor.h", 0.001, Quality.SENSOR, Provenance.VAILLANT_MYPYLLANT, "mypyllant:h")])
    t.last_states = {"sensor.h": HAState("sensor.h", "1", {}, platform="mypyllant")}
    t.last_states["sensor.h"].unique_id = f"mypyllant_home-1_{UUID}_5_1"
    return t


def test_only_this_homes_heating_is_counted():
    first = date(2026, 12, 1)
    t = provider([export(first, [1, 2], uuid="backup-heater"), export(first, [30, 40]), export(first, [500, 500], system="mums", uuid=OTHER)])
    assert asyncio.run(t.vaillant_days(first, first + timedelta(days=2))) == {"2026-12-01": 31.0, "2026-12-02": 42.0}
    assert t.client.calls[0][:2] == ("mypyllant", "export") and t.client.calls[0][2]["resolution"] == "DAY"


def test_client_refuses_any_other_service():
    with pytest.raises(PermissionError):
        asyncio.run(HAClient("http://x", "t").service_response("climate", "set_temperature", {}))


@pytest.fixture
def platform(tmp_path):
    p = build_platform(Settings(data_mode=DataMode.SIMULATED, database_url=f"sqlite:///{tmp_path / 'v.sqlite'}", sim_days=0))
    asyncio.run(p.bootstrap(0))
    p.clock = type("K", (), {"now": lambda self: NOW})()
    t_in, t_out, q, _, ends = house()
    start = datetime(2027, 1, 1, tzinfo=timezone.utc) - timedelta(days=45)
    hours = np.arange(45 * 24 + 1)
    with session_scope(p.settings.database_url) as s:
        s.query(m.SensorMeasurement).delete()
        for sig, vals in ((Signal.INDOOR_TEMPERATURE, np.interp(hours / 24, np.arange(46), ends)), (Signal.OUTDOOR_TEMPERATURE, t_out[np.minimum(hours // 24, 44)])):
            repo.upsert_measurements(s, p.property_id, [Measurement(signal=sig, ts=start + timedelta(hours=int(h)), value=float(v), quality=Quality.SENSOR,
                                                                    provenance=Provenance.HOME_ASSISTANT, source_ref="x") for h, v in zip(hours, vals)])
    p.telemetry = provider([export(start.date(), q * 24)])
    p._memo.clear()
    return p


def test_past_energy_answers_heat_loss_and_storage_at_once(platform):
    p = platform
    with session_scope(p.settings.database_url) as s:
        assert p.thermal_estimate(s, now=NOW)["status"] == "waiting" and p.history_offer(s)
    asyncio.run(p.fetch_vaillant_history())
    assert p.history_fetch == {"state": "done", "message": "Found 45 days of heating."}
    with session_scope(p.settings.database_url) as s:
        est = p.thermal_estimate(s, now=NOW)
        assert est["status"] == "ok" and est["heat_loss_w_per_k"] == pytest.approx(190, rel=0.15)
        assert est["capacity_kwh_per_k"] == pytest.approx(C, rel=0.25) and est["confidence"] >= 0.5
        assert not p.history_offer(s)


def test_a_failed_fetch_says_what_to_do_and_can_be_repeated(platform):
    p = platform
    p.telemetry.client.answer = RuntimeError("403 Out of call volume quota. Quota will be replenished in 00:31:44.")
    asyncio.run(p.fetch_vaillant_history())
    assert p.history_fetch["state"] == "failed" and "about 32 minutes" in p.history_fetch["message"]
    with session_scope(p.settings.database_url) as s:
        assert p.history_offer(s)
    assert "HACS" in why_history_failed("HA ws error: {'code': 'not_found'}") and "outages" in why_history_failed("timeout")
