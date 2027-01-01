"""The heating curve under control: what it may do, and that the home's own value always comes back."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from heat_pump_pilot.control import Controller
from heat_pump_pilot.control.controller import curve_limits, curve_options
from heat_pump_pilot.db import models as m
from heat_pump_pilot.db import session_scope
from heat_pump_pilot.model.curve import HourRow, Radiators, fit_radiators
from heat_pump_pilot.optimiser import MPCInputs, build_mpc_plan, optimise

from test_control import make

UTC = timezone.utc
NOW = datetime(2027, 1, 2, 0, 0, tzinfo=UTC)
CURVE = "number.home_circuit_0_heating_curve"


def plan(curve, mode="boost", now=NOW, own=0.4):
    return {"status": "model_based", "model": {"setpoint_c": 22.0, "tolerance_c": 1.0},
            "curve": {"entity_id": CURVE, "own": own, "min": 0.1, "max": 4.0, "step": 0.05},
            "predicted": [{"start": (now - timedelta(minutes=5)).isoformat(), "mode": mode, "curve": curve}]}


@pytest.fixture
def home(tmp_path):
    settings, _c, adapter = make(tmp_path=tmp_path)
    settings.data_dir = tmp_path
    adapter.targets.update({"climate.zone": 22.0, CURVE: 0.4})
    return settings, Controller(settings, adapter, property_id=_c.property_id), adapter


def step(c, settings, p, now=NOW, indoor=20.8, age=5, conf=0.8):
    with session_scope(settings.database_url) as s:
        return asyncio.run(c.step(s, now, p, indoor, timedelta(minutes=age), conf))


def writes(adapter):
    return [v for e, v in adapter.calls if e == CURVE]


def test_raises_the_curve_then_puts_it_back(home):
    settings, c, adapter = home
    step(c, settings, plan(0.55))
    assert adapter.targets[CURVE] == 0.55 and adapter.targets["climate.zone"] == 22.0  # room is short of target: curve alone
    assert c.heating_now() == "controlling" and c.status()["curve"]["own"] == 0.4
    later = NOW + timedelta(minutes=30)
    step(c, settings, plan(0.4, "hold", later), now=later)
    assert adapter.targets[CURVE] == 0.4 and c.curve is None


def test_every_value_is_limited_whatever_the_plan_says(home):
    settings, c, adapter = home
    step(c, settings, plan(3.0))
    assert adapter.targets[CURVE] == pytest.approx(0.6)
    assert curve_limits(1.2) == (pytest.approx(0.84), pytest.approx(1.5))
    assert curve_limits(0.4, 0.35, 0.5) == (0.35, 0.5)
    assert curve_options(0.4, 0.05) == [0.3, 0.35, 0.45, 0.5, 0.55, 0.6]


def test_power_cut_puts_the_own_curve_back(home):
    settings, c, adapter = home
    step(c, settings, plan(0.55))
    assert json.loads((settings.data_dir / "control_hold.json").read_text())["curve"]["own"] == 0.4
    after = Controller(settings, adapter, property_id=c.property_id)  # no release ran
    assert after.own_curve(CURVE, 0.55, NOW) == 0.4
    settings.control_enabled = False
    step(after, settings, plan(0.55), now=NOW + timedelta(minutes=5))
    assert adapter.targets[CURVE] == 0.4 and after.curve is None


def test_restart_carries_on_without_taking_the_raised_curve_as_the_homes_own(home):
    settings, c, adapter = home
    step(c, settings, plan(0.55))
    after = Controller(settings, adapter, property_id=c.property_id)
    t = NOW + timedelta(minutes=30)
    step(after, settings, plan(0.6, now=t), now=t)
    assert adapter.targets[CURVE] == 0.6 and after.curve["own"] == 0.4


def test_room_target_survives_a_power_cut_too(home):
    settings, c, adapter = home
    step(c, settings, plan(0.4, "coast"), indoor=22.0)
    assert adapter.targets["climate.zone"] == 21.0
    after = Controller(settings, adapter, property_id=c.property_id)
    step(after, settings, plan(0.4, "coast"), age=90, now=NOW + timedelta(minutes=5))
    assert adapter.targets["climate.zone"] == 22.0 and not after.holding


@pytest.mark.parametrize("change", [{"age": 90}, {"conf": 0.2}])
def test_any_failed_guard_puts_it_back(home, change):
    settings, c, adapter = home
    step(c, settings, plan(0.55))
    step(c, settings, plan(0.55), now=NOW + timedelta(minutes=5), **change)
    assert adapter.targets[CURVE] == 0.4


def test_switch_off_and_stop_put_it_back(home):
    settings, c, adapter = home
    step(c, settings, plan(0.55))
    settings.control_curve = False
    step(c, settings, plan(0.55), now=NOW + timedelta(minutes=5))
    assert adapter.targets[CURVE] == 0.4
    settings.control_curve = True
    t = NOW + timedelta(hours=1)
    step(c, settings, plan(0.55, now=t), now=t)
    assert adapter.targets[CURVE] == 0.55
    with session_scope(settings.database_url) as s:
        asyncio.run(c.release(s, t, "add-on stopping"))
    assert adapter.targets[CURVE] == 0.4


def test_a_failed_put_back_is_tried_again(home):
    settings, c, adapter = home
    step(c, settings, plan(0.55))
    adapter.fail = True
    step(c, settings, plan(0.55), now=NOW + timedelta(minutes=5), age=90)
    assert c.curve["own"] == 0.4
    adapter.fail = False
    step(c, settings, plan(0.55), now=NOW + timedelta(minutes=10), age=90)
    assert adapter.targets[CURVE] == 0.4 and c.curve is None


def test_a_change_by_hand_stands(home):
    settings, c, adapter = home
    step(c, settings, plan(0.55))
    adapter.targets[CURVE] = 0.7
    step(c, settings, plan(0.55), now=NOW + timedelta(minutes=5))
    for i in (10, 60):
        t = NOW + timedelta(minutes=i)
        step(c, settings, plan(0.55, now=t), now=t)
    assert adapter.targets[CURVE] == 0.7 and writes(adapter) == [0.55] and c.override_until


def test_a_slow_reading_is_not_mistaken_for_a_person(home):
    settings, c, adapter = home
    step(c, settings, plan(0.55))
    adapter.targets[CURVE] = 0.4  # Home Assistant still shows the old value
    step(c, settings, plan(0.55), now=NOW + timedelta(minutes=5))
    assert c.curve and not c.override_until
    # and after putting it back, a stale raised value is not taken as the home's own
    adapter.targets[CURVE] = 0.55
    step(c, settings, plan(0.55), now=NOW + timedelta(minutes=10), age=90)
    adapter.targets[CURVE] = 0.55
    assert c.own_curve(CURVE, 0.55, NOW + timedelta(minutes=15)) == 0.4
    assert Controller(settings, adapter, property_id=c.property_id).own_curve(CURVE, 0.55, NOW + timedelta(minutes=15)) == 0.4


def test_cool_house_may_be_heated_but_not_eased(home):
    settings, c, adapter = home
    step(c, settings, plan(0.3, "ease"), indoor=20.0)
    assert not writes(adapter)
    step(c, settings, plan(0.55), indoor=20.0)
    assert writes(adapter) == [0.55]


def test_own_changes_are_not_read_as_a_new_curve(home):
    settings, c, adapter = home
    from heat_pump_pilot.service import build_platform

    step(c, settings, plan(0.55))
    t = NOW + timedelta(minutes=30)
    step(c, settings, plan(0.4, "hold", t), now=t)
    p = build_platform(settings)
    p.property_id = c.property_id
    with session_scope(settings.database_url) as s:
        assert {r.action for r in s.query(m.ControlExecutionLog).all()} >= {"curve.auto.set", "curve.auto.end"}
        periods = p._auto_curve_periods(s, NOW - timedelta(days=1), NOW + timedelta(hours=3))
        assert len(periods) == 1 and periods[0][0] < NOW and periods[0][1] > t


# ---------------------------------------------------------------- learning and planning
def test_radiators_are_learned_across_different_curves():
    true = Radiators(k=0.13, g=1.3, dt_half=2.5, hours=0, spread=0)
    rows = []
    for i in range(30):
        curve, out = (0.4, 0.55, 0.3)[i % 3], i % 8 - 2.0
        flow = true.flow_c(curve, out, 22.0)
        rows.append((HourRow(t_out=out, t_in=20.8, t_set=22.0, flow=flow, flow_set=flow, ret=flow - 5, heat_kwh=float(true.output_kw(curve, out, 22.0, 20.8)), dhw_kwh=0.0, elec_kwh=1.0), curve))
    fit = fit_radiators(rows)
    assert fit["status"] == "ok" and fit["radiators"].g == pytest.approx(1.3, abs=0.01) and fit["radiators"].k == pytest.approx(0.13, abs=0.005)
    assert fit_radiators(rows[:8])["status"] == "waiting"
    assert "minimum flow" in fit_radiators(rows, min_flow=50.0)["reason"]


def heavy_house(rate, **kw):
    st = [NOW + timedelta(minutes=30 * i) for i in range(96)]
    args = dict(starts=st, rate_p=[rate((s.hour + s.minute / 60)) for s in st], t_out=[3.0] * 96, ua_w_per_k=220.0, capacity_kwh_per_k=14.15,
                internal_gain_kw=0.4, cop_fn=lambda t: 3.4 + 0.07 * t, hp_capacity_kw=4.0, t_in0=20.8, setpoint_c=22.0,
                radiators=Radiators(0.19, 1.3, 2.5, 20, 0.2), base_curve=0.4, curves=curve_options(0.4, 0.05), max_output_kw=7.0)
    return MPCInputs(**{**args, **kw})


def cheap_nights(h):
    return 6.6 if h >= 23.5 or h < 5.5 else 32.9


def test_stores_heat_on_cheap_nights_without_running_cooler():
    r = optimise(heavy_house(cheap_nights))
    assert r["baseline_cost_p"] - r["cost_p"] > 50
    assert r["mean_c"] >= r["baseline_mean_c"] - 0.03
    assert all(s["t_in"] >= min(s["t_in_baseline"], 22.0) - 0.55 for s in r["slots"])
    assert all(s["rate_p"] < 10 for s in r["slots"] if s["curve"] > 0.45)


def test_steady_when_there_is_nothing_to_shift():
    for price in (7.3, 27.0):  # the battery covering the day, or a flat tariff
        r = optimise(heavy_house(lambda h, p=price: p))
        assert r["cost_p"] == r["baseline_cost_p"] and {s["mode"] for s in r["slots"]} <= {"hold", "off"}


def test_hotter_water_is_charged_for():
    """A price gap smaller than the efficiency lost does not trigger a raise."""
    r = optimise(heavy_house(lambda h: 27.0 if h < 6 else 28.0))
    assert max(s["curve"] for s in r["slots"]) <= 0.4


def test_never_raises_to_water_hotter_than_the_limit():
    r = optimise(heavy_house(cheap_nights, t_out=[-8.0] * 96, base_curve=0.55, curves=curve_options(0.55, 0.05)))
    rad = Radiators(0.19, 1.3, 2.5, 20, 0.2)
    assert all(rad.flow_c(s["curve"], -8.0, 22.0) <= 45.0 for s in r["slots"] if s["curve"] > 0.55)


def test_without_the_curve_it_claims_only_what_a_thermostat_can_do():
    """A house already below its target, with the heat pump flat out on its curve: moving the target does nothing."""
    r = optimise(heavy_house(cheap_nights, radiators=None, base_curve=None, curves=[], ua_w_per_k=260.0))
    assert r["cost_p"] == r["baseline_cost_p"]


def test_plan_explains_the_curve():
    p = build_mpc_plan(heavy_house(cheap_nights), NOW)
    assert any("curve raised from 0.40" in a["reason"] for a in p["actions"] if a["kind"] == "preheat_space")
    assert any(a["kind"] == "ease_space" for a in p["actions"])
    assert any("same average room temperature" in x for x in p["assumptions"])


def test_a_raise_ends_when_the_cheap_price_does():
    r = optimise(heavy_house(cheap_nights, last_choice=("boost", 0.6)))
    assert all(s["rate_p"] < 10 for s in r["slots"][13:] if s["curve"] > 0.45)
    changes = sum(a["curve"] != b["curve"] for a, b in zip(r["slots"], r["slots"][1:]))
    assert changes <= 12  # over two days


def test_fresh_plans_do_not_keep_putting_off_the_raise():
    """Planning again every half hour, with what is set now carried over, still uses the cheap hours."""
    inp, last, temp, raised = heavy_house(cheap_nights), ("hold", 0.4), 20.8, 0
    for k in range(12):  # midnight to six
        r = optimise(heavy_house(cheap_nights, starts=inp.starts[k:], rate_p=inp.rate_p[k:], t_out=inp.t_out[k:], t_in0=temp, last_choice=last))
        s = r["slots"][0]
        last, temp = (s["mode"], s["curve"]), s["t_in"]
        raised += s["rate_p"] < 10 and s["curve"] > 0.45
    assert raised >= 8


def test_never_warms_the_house_above_target_at_the_dearest_price():
    for t0, out in ((20.8, 3.0), (20.6, 13.0)):
        r = optimise(heavy_house(cheap_nights, t_in0=t0, setpoint_c=21.0, t_out=[out] * 96, capacity_kwh_per_k=6.9))
        assert all(s["rate_p"] < 10 for s in r["slots"] if s["mode"] == "boost")


def test_a_slow_thermostat_reading_does_not_leave_the_boosted_target_behind(home):
    """1 January 2027: 22 was raised to 23.5, Home Assistant went on showing 22, and that was taken for a change by hand."""
    settings, c, adapter = home
    boost = plan(0.4, "boost")
    del boost["curve"]
    step(c, settings, boost, indoor=21.5)
    sent = adapter.targets["climate.zone"]
    assert sent > 22.0
    adapter.targets["climate.zone"] = 22.0  # still the old reading
    step(c, settings, boost, now=NOW + timedelta(minutes=5), indoor=21.5)
    assert c.holding and c.override_until is None and c.own_setpoint(22.0, NOW) == 22.0
    adapter.targets["climate.zone"] = sent  # shown at last
    t = NOW + timedelta(minutes=30)
    step(c, settings, plan(0.4, "hold", t), now=t, indoor=21.5)
    assert adapter.targets["climate.zone"] == 22.0 and not c.holding
    adapter.targets["climate.zone"] = sent  # and the raised value lingers after it was put back
    step(c, settings, plan(0.4, "hold", t), now=t + timedelta(minutes=5), indoor=21.5)
    assert c.baseline_setpoint_c == 22.0 and c.own_setpoint(sent, t + timedelta(minutes=5)) == 22.0
    again = Controller(settings, adapter, property_id=c.property_id)
    assert again.own_setpoint(sent, t + timedelta(minutes=5)) == 22.0  # also after a restart


def test_a_person_turning_it_up_is_still_obeyed_at_once(home):
    settings, c, adapter = home
    step(c, settings, plan(0.4, "coast"), indoor=22.0)
    adapter.targets["climate.zone"] = 19.0
    step(c, settings, plan(0.4, "coast"), now=NOW + timedelta(minutes=5), indoor=22.0)
    assert c.override_until and not c.holding and adapter.targets["climate.zone"] == 19.0


def test_a_change_that_never_arrives_ends_at_the_homes_own_target(home):
    settings, c, adapter = home
    step(c, settings, plan(0.4, "coast"), indoor=22.0)
    adapter.targets["climate.zone"] = 22.0
    step(c, settings, plan(0.4, "coast"), now=NOW + timedelta(minutes=25), indoor=22.0)
    assert not c.holding and adapter.calls[-1] == ("climate.zone", 22.0)
