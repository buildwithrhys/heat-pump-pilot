"""The comparison with a boiler must cover the heating, or say that it cannot."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest

from heat_pump_pilot.config import DataMode, Settings
from heat_pump_pilot.db import models as m
from heat_pump_pilot.db import session_scope
from heat_pump_pilot.domain import Measurement, Provenance, Quality, Signal
from heat_pump_pilot.service import build_platform
from heat_pump_pilot.service import repository as repo

DAY = date(2027, 1, 1)


def costs(tmp_path, space, water=(3.74, 10.84, 7.29)):
    p = build_platform(Settings(data_mode=DataMode.SIMULATED, database_url=f"sqlite:///{tmp_path / 'f.sqlite'}", sim_days=0, comparison_fuel="oil", oil_price_p_per_litre=88.0, boiler_efficiency=0.85))
    asyncio.run(p.bootstrap(0))
    p.clock = type("K", (), {"now": lambda self: datetime(2027, 1, 1, 23, tzinfo=timezone.utc)})()
    t0 = datetime(2027, 1, 1, tzinfo=timezone.utc)
    sigs = [(Signal.HP_ELEC_HEATING_KWH, space[0]), (Signal.HP_HEAT_HEATING_KWH, space[1]), (Signal.HP_ENV_HEATING_KWH, space[2]),
            (Signal.HP_ELEC_DHW_KWH, water[0]), (Signal.HP_HEAT_DHW_KWH, water[1]), (Signal.HP_ENV_DHW_KWH, water[2])]
    with session_scope(p.settings.database_url) as s:
        s.query(m.SensorMeasurement).delete()
        for sig, total in sigs:
            repo.upsert_measurements(s, p.property_id, [Measurement(signal=sig, ts=t0 + timedelta(hours=h), value=total * h / 12, quality=Quality.SENSOR, provenance=Provenance.HOME_ASSISTANT, source_ref=sig.value) for h in range(13)])
        p._memo.clear()
        return p._energy_costs(s, DAY, DAY + timedelta(days=1))


def test_a_near_miss_is_used_at_the_lower_heat_figure(tmp_path):
    """1 January 2027: 10.56 kWh of electricity and 26.0 from the air, but 32.1 of heat. Heating was dropped and £1.08 shown for hot water alone."""
    c = costs(tmp_path, (10.56, 32.14, 26.0))
    g = c["gas_equivalent"]
    assert g["complete"] and g["rough"]
    assert g["cost_pence"] == pytest.approx((32.14 + 10.84) / 0.85 / 10.35 * 88, rel=0.02)
    assert c["space_heating"]["cop"] == pytest.approx(3.04, abs=0.03) and c["space_heating"]["pence_per_kwh_heat"] is not None or c["space_heating"]["cost_pence"] == 0
    assert c["heat_pump_read_to"].startswith("2027-01-01T12")


def test_no_comparison_when_the_heating_cannot_be_counted(tmp_path):
    c = costs(tmp_path, (10.56, 12.0, 26.0))
    assert c["gas_equivalent"]["complete"] is False and c["space_heating"]["cop"] is None


def test_figures_that_add_up_are_not_called_rough(tmp_path):
    g = costs(tmp_path, (10.0, 36.0, 26.0))["gas_equivalent"]
    assert g["complete"] and not g["rough"]
