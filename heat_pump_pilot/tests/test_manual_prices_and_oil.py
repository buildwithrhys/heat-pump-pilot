"""Prices typed on the Settings tab (suppliers other than Octopus) and the heating oil comparison."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from heat_pump_pilot.config import DataMode, Settings
from heat_pump_pilot.db import models as m
from heat_pump_pilot.db import session_scope
from heat_pump_pilot.pricing.manual import MANUAL_CODE, TariffSource, manual_rates, parse_schedule, price_at
from heat_pump_pilot.service.platform import OIL_KWH_PER_LITRE, build_platform
from heat_pump_pilot.service.settings_store import SettingsError, validate

UTC = timezone.utc


@pytest.mark.parametrize("text,expected", [
    ("24.5", [(0, 24.5)]), ("24.5p", [(0, 24.5)]),
    ("00:00 7.9, 05:00 26.5", [(0, 7.9), (300, 26.5)]),
    ("05:00 26.5p; 0:00 7.9p", [(0, 7.9), (300, 26.5)]),
    ("23:30=7, 05:30=28", [(330, 28.0), (1410, 7.0)]),
])
def test_schedule_is_read(text, expected):
    assert parse_schedule(text) == expected


@pytest.mark.parametrize("text", ["", "cheap", "05:15 7", "24:00 7", "00:00 7, 00:00 8", "00:00", "00:00 2650", "00:00 7 05:00 26"])
def test_bad_schedules_are_refused_with_a_reason(text):
    with pytest.raises(ValueError) as e:
        parse_schedule(text)
    assert len(str(e.value)) > 15


def test_window_over_midnight_and_clock_change():
    sched = parse_schedule("23:30 7, 05:30 28")
    assert price_at(sched, datetime(2027, 1, 5, 0, 0, tzinfo=UTC)) == 7
    assert price_at(sched, datetime(2027, 1, 5, 5, 30, tzinfo=UTC)) == 28
    assert price_at(sched, datetime(2027, 7, 5, 4, 30, tzinfo=UTC)) == 28  # 05:30 in British Summer Time
    assert price_at(sched, datetime(2027, 7, 5, 22, 30, tzinfo=UTC)) == 7
    assert len(manual_rates(sched, datetime(2027, 1, 5, tzinfo=UTC), datetime(2027, 1, 6, tzinfo=UTC))) == 48


def test_setting_validates_and_clears():
    assert validate("manual_rates", "  00:00 7.9,  05:00 26.5 ") == "00:00 7.9, 05:00 26.5"
    assert validate("manual_rates", "") is None
    with pytest.raises(SettingsError):
        validate("manual_rates", "nonsense")


class _Inner:
    name = "supplier"
    extra = "kept"

    async def snapshot(self):
        return "from supplier"


async def test_source_uses_the_supplier_until_prices_are_typed():
    now = datetime(2027, 1, 5, 10, 7, tzinfo=UTC)
    st = SimpleNamespace(manual_rates=None, manual_standing_charge_p_per_day=None)
    src = TariffSource(_Inner(), st, SimpleNamespace(now=lambda: now))
    assert await src.snapshot() == "from supplier" and src.name == "supplier" and src.extra == "kept"
    assert not hasattr(src, "metered_intervals")
    st.manual_rates, st.manual_standing_charge_p_per_day = "00:00 7.9, 05:00 26.5", 55.0
    snap = await src.snapshot()
    assert snap.import_tariff_code == MANUAL_CODE and len(snap.rates) == 144
    assert snap.rates[0].start == datetime(2027, 1, 5, tzinfo=UTC) and snap.standing_charges[0].pence_per_day == 55.0
    assert (await src.health()).ok


@pytest.fixture
def plat(tmp_path):
    p = build_platform(Settings(data_mode=DataMode.SIMULATED, database_url=f"sqlite:///{tmp_path / 's.sqlite'}", sim_days=10, data_dir=tmp_path))
    asyncio.run(p.bootstrap())
    return p


def _costs(p, a, b):
    with session_scope(p.settings.database_url) as s:
        return p._energy_costs(s, a, b)


def _rates(p):
    with session_scope(p.settings.database_url) as s:
        return {r.start: r.rate_p_per_kwh for r in s.query(m.TariffRateInterval).filter_by(tariff_code=MANUAL_CODE)}


def test_typed_prices_cost_the_history_and_a_later_change_does_not_rewrite_it(plat):
    p = plat
    p.settings_store.update({"manual_rates": "20", "manual_standing_charge_p_per_day": 50}, p.settings)
    asyncio.run(p.poll_once())
    assert p.last_poll["tariff_code"] == MANUAL_CODE
    now = p.clock.now()
    day = (now - timedelta(days=3)).date()
    c = _costs(p, day, day + timedelta(days=1))
    assert c["tariff_code"] == MANUAL_CODE and c["heat_pump_total"]["kwh_electric"] > 0
    assert c["space_heating"]["cost_pence"] == pytest.approx(c["space_heating"]["kwh_electric"] * 20, rel=0.01)
    assert c["standing_charge_pence"] == pytest.approx(50)

    p.settings_store.update({"manual_rates": "21"}, p.settings)  # within a day of first entry: a correction
    asyncio.run(p.poll_once())
    assert set(_rates(p).values()) == {21.0}

    with session_scope(p.settings.database_url) as s:  # the same prices, in use for a month
        s.query(m.TariffRateInterval).filter_by(tariff_code=MANUAL_CODE).update({"observed_at": now - timedelta(days=30)})
    p.settings_store.update({"manual_rates": "30"}, p.settings)
    asyncio.run(p.poll_once())
    from heat_pump_pilot.pricing.manual import local_midnight
    from heat_pump_pilot.timeutils import LONDON
    today = local_midnight(now.astimezone(LONDON).date())
    got = _rates(p)
    assert {v for k, v in got.items() if k.replace(tzinfo=UTC) < today} == {21.0}
    assert {v for k, v in got.items() if k.replace(tzinfo=UTC) >= today} == {30.0}

    p.settings_store.update({"manual_rates": None}, p.settings)
    asyncio.run(p.poll_once())
    assert p.last_poll["tariff_code"] != MANUAL_CODE


def test_price_boxes_are_hidden_only_while_the_suppliers_prices_are_read(plat):
    p = plat
    asyncio.run(p.poll_once())
    assert p.settings_document()["supplier_prices_read"] is True

    p.settings_store.update({"manual_rates": "20"}, p.settings)  # typed prices must stay visible, or they could not be cleared
    assert p.supplier_prices_read() is False
    p.settings_store.update({"manual_rates": None}, p.settings)

    code = p.last_poll["tariff_code"]
    p.last_poll["tariff_code"] = None  # no supplier found, although other tariffs' prices are stored for comparison
    assert p.supplier_prices_read() is False

    p.last_poll["tariff_code"] = code
    with session_scope(p.settings.database_url) as s:  # the supplier's prices stopped arriving
        s.query(m.TariffRateInterval).filter(m.TariffRateInterval.tariff_code == code, m.TariffRateInterval.end > p.clock.now()).delete()
    assert p.supplier_prices_read() is False


def test_oil_comparison(plat):
    p = plat
    day = (p.clock.now() - timedelta(days=3)).date()
    gas = _costs(p, day, day + timedelta(days=1))["gas_equivalent"]
    assert gas["fuel"] == "gas" and gas["litres"] is None
    p.settings_store.update({"comparison_fuel": "oil", "oil_price_p_per_litre": 80, "gas_standing_charge_p_per_day": 35}, p.settings)
    p._memo.clear()
    oil = _costs(p, day, day + timedelta(days=1))["gas_equivalent"]
    assert oil["fuel"] == "oil" and oil["kwh_gas"] == gas["kwh_gas"] > 0
    assert oil["litres"] == pytest.approx(oil["kwh_gas"] / OIL_KWH_PER_LITRE, abs=0.01)
    assert oil["cost_pence"] == pytest.approx(oil["kwh_gas"] / OIL_KWH_PER_LITRE * 80, abs=0.05)
    assert oil["standing_charge_pence"] == 0 and "oil boiler" in oil["note"]
