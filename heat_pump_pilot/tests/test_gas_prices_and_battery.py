"""Gas at published prices, the heat pump's cost with a battery, and half-hours that are still filling up."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from heat_pump_pilot.analytics.supply import HourSupply, blended_cost, home_supply
from heat_pump_pilot.config import DataMode, Settings
from heat_pump_pilot.db import session_scope
from heat_pump_pilot.db.session import as_utc
from heat_pump_pilot.pricing.gas import cap_price, nearest_region, value_on
from heat_pump_pilot.pricing.octopus_api import OctopusAPI
from heat_pump_pilot.service import build_platform
from heat_pump_pilot.service import repository as repo
from heat_pump_pilot.service.settings_store import SettingsStore

UTC = timezone.utc
H = datetime(2026, 12, 30, tzinfo=UTC)
ROWS = [{"value_inc_vat": 11.07666, "valid_from": "2027-01-01T00:00:00Z", "valid_to": None, "payment_method": "DIRECT_DEBIT"},
        {"value_inc_vat": 11.67138, "valid_from": "2027-01-01T00:00:00Z", "valid_to": None, "payment_method": "NON_DIRECT_DEBIT"},
        {"value_inc_vat": 8.085525, "valid_from": "2026-09-30T23:00:00Z", "valid_to": "2027-01-01T00:00:00Z", "payment_method": "DIRECT_DEBIT"}]


def test_each_day_uses_the_direct_debit_price_of_that_day():
    assert value_on(ROWS, date(2026, 12, 31), False) == 8.085525
    assert value_on(ROWS, date(2027, 1, 1), False) == 11.07666
    assert value_on(ROWS, date(2026, 9, 1), False) is None  # not published: the caller falls back
    fix = [{"value_inc_vat": 9.1, "valid_from": "2026-12-16T00:00:00Z", "valid_to": None, "payment_method": None}]
    assert value_on(fix, date(2026, 11, 1), True) == 9.1  # a fixed deal is one price throughout


def test_region_guess_and_cap():
    assert nearest_region(51.5, -3.2) == "K" and nearest_region(55.9, -4.25) == "N" and nearest_region(51.5, -0.1) == "C"
    assert nearest_region(48.8, 2.3) is None and nearest_region(None, None) is None
    assert cap_price(date(2026, 12, 31)) == (7.97, 29.68) and cap_price(date(2027, 2, 1)) == (10.96, 29.65)


def _api(fail=False, asked=None):
    def handle(req: httpx.Request) -> httpx.Response:
        if asked is not None:
            asked.append(str(req.url))
        if fail:
            return httpx.Response(500)
        if "/gas-tariffs/" in req.url.path:
            return httpx.Response(200, json={"results": ROWS if "unit-rates" in req.url.path else [{"value_inc_vat": 29.0, "valid_from": None, "valid_to": None, "payment_method": None}]})
        return httpx.Response(200, json={"results": [
            {"code": "VAR-22-11-01", "available_from": "2023-03-28T00:00:00Z", "direction": "IMPORT"}, {"code": "VAR-BB-23-04-01", "available_from": "2026-04-01T00:00:00Z", "direction": "IMPORT"}]})
    return OctopusAPI(transport=httpx.MockTransport(handle))


def _platform(tmp_path, **kw):
    settings = Settings(data_mode=DataMode.SIMULATED, database_url=f"sqlite:///{tmp_path / 'g.sqlite'}", sim_days=4, data_dir=tmp_path, **kw)
    p = build_platform(settings)
    asyncio.run(p.bootstrap())
    return p


def test_prices_are_fetched_once_a_day_kept_across_restarts_and_survive_an_outage(tmp_path):
    p = _platform(tmp_path)
    p.last_poll["tariff_code"] = "E-1R-INTELLI-VAR-24-10-29-K"
    p.clock = type("C", (), {"now": lambda self: datetime(2027, 1, 1, 9, tzinfo=UTC)})()
    before = p.gas_day(date(2026, 12, 31))
    assert before.unit_p_per_kwh == 7.97 and not before.published  # the cap, until prices arrive
    asked: list[str] = []
    p.octopus_api = _api(asked=asked)
    assert asyncio.run(p.refresh_gas_prices()) is True
    assert any("G-1R-VAR-22-11-01-K/standard-unit-rates" in u for u in asked)
    assert asyncio.run(p.refresh_gas_prices()) is False
    got = p.gas_day(date(2026, 12, 31))
    assert (got.unit_p_per_kwh, got.standing_p_per_day, got.published) == (8.085525, 29.0, True)
    p.octopus_api = _api(fail=True)
    p.clock = type("C", (), {"now": lambda self: datetime(2027, 1, 2, 9, tzinfo=UTC)})()
    assert asyncio.run(p.refresh_gas_prices()) is False and p.gas_day(date(2027, 1, 2)).unit_p_per_kwh == 11.07666
    p.gas_prices = {}  # a restart
    assert p.gas_day(date(2027, 1, 2)).unit_p_per_kwh == 11.07666


def test_comparison_prices_each_day_and_adds_its_standing_charge(tmp_path):
    p = _platform(tmp_path)
    day = (p.clock.now() - timedelta(days=2)).date()
    prices = {day: 8.0, day + timedelta(days=1): 11.0}
    from heat_pump_pilot.pricing.gas import GasDay
    p.gas_day = lambda d: GasDay(prices[d], 30.0, True)
    with session_scope(p.settings.database_url) as s:
        both, one, two = (p._energy_costs(s, a, b)["gas_equivalent"] for a, b in
                          ((day, day + timedelta(days=2)), (day, day + timedelta(days=1)), (day + timedelta(days=1), day + timedelta(days=2))))
    assert one["price_p_per_kwh"] == 8.0 and two["price_p_per_kwh"] == 11.0 and 8.0 < both["price_p_per_kwh"] < 11.0
    assert both["standing_charge_pence"] == 60.0 and both["days_used"] == 2
    assert both["cost_pence"] == pytest.approx(one["cost_pence"] + two["cost_pence"], abs=0.05)


def test_upgrade_keeps_a_typed_price_and_drops_the_old_default(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"gas_price_p_per_kwh": 6.24, "migrated_from_options": True}))
    assert SettingsStore.load(tmp_path).values["gas_tariff"] == "flexible"
    f.write_text(json.dumps({"gas_price_p_per_kwh": 7.1, "migrated_from_options": True}))
    st = SettingsStore.load(tmp_path)
    assert st.values["gas_tariff"] == "own" and st.values["gas_price_p_per_kwh"] == 7.1


def test_battery_electricity_costs_what_it_cost_to_charge():
    night, evening = H + timedelta(hours=1), H + timedelta(hours=18)
    got = home_supply({night: 12.0, evening: 1.0}, {night: 10.0}, {night: 0.0, evening: 3.0}, {}, {}, lambda h: 7.0 if h == night else 30.0)
    assert got[night] == HourSupply(2.0, 0.0, 7.0, False)
    assert got[evening].battery_price == pytest.approx(7.0)
    # 2 kWh in the evening: a quarter from the grid at 30p, three quarters from the battery at 7p
    assert blended_cost(2.0, 30.0, 2.0, got[evening]) == pytest.approx(2 * (0.25 * 30 + 0.75 * 7))


def test_solar_is_free_only_when_the_sun_is_out():
    assert blended_cost(2.0, 30.0, 2.0, HourSupply(1.0, 0.0, 0.0, True)) == pytest.approx(30.0)  # half grid, half sun
    assert blended_cost(2.0, 30.0, 2.0, HourSupply(1.0, 0.0, 0.0, False)) == pytest.approx(60.0)  # readings out of step, not sunshine
    assert blended_cost(1.0, 30.0, 1.0, HourSupply(0.0, 0.0, 0.0, False)) == 30.0


def test_battery_charged_by_the_sun_and_exported_discharge():
    a, b = H + timedelta(hours=12), H + timedelta(hours=19)
    got = home_supply({a: 0.0, b: 0.0}, {a: 5.0}, {a: 0.0, b: 4.0}, {b: 3.0}, {a: 5.0}, lambda h: 30.0)
    assert got[b].battery_price == 0.0 and got[b].battery_kwh == 1.0
    assert a not in home_supply({}, {a: 5.0}, {}, {}, {}, lambda h: 30.0)  # no meter reading: the caller uses the grid price


def test_a_half_hour_still_filling_up_is_corrected(tmp_path):
    p = _platform(tmp_path)
    t = H + timedelta(hours=3)
    with session_scope(p.settings.database_url) as s:
        assert repo.upsert_metered_intervals(s, p.property_id, [(t, t + timedelta(minutes=30), 0.2)]) == 1
        s.flush()
        assert repo.upsert_metered_intervals(s, p.property_id, [(t, t + timedelta(minutes=30), 3.1)]) == 1
        s.flush()
        rows = repo.metered_intervals_for(s, p.property_id, t, t + timedelta(hours=1))
        assert [(as_utc(r.start), r.kwh) for r in rows] == [(t, 3.1)]
        assert repo.drop_part_filled_intervals(s, p.property_id) == 0  # already done when the home was set up
