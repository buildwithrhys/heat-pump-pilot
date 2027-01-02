"""Faults seen on a real night: a steady room taken for a dead sensor, and the hot water target raised again every hour."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from heat_pump_pilot.control import Controller
from heat_pump_pilot.integrations.homeassistant.client import HAState
from heat_pump_pilot.integrations.homeassistant.providers import HATelemetryProvider
from heat_pump_pilot.optimiser.mpc import schedule_hot_water

from test_control import make, run
from test_curve_control import cheap_nights, heavy_house

UTC = timezone.utc
NOW = datetime(2027, 1, 2, 0, 0, tzinfo=UTC)
TANK = "water_heater.tank"


def reheat(start, minutes):
    return {"status": "indicative", "actions": [{"kind": "heat_hot_water", "start": start.isoformat(), "end": (start + timedelta(minutes=minutes)).isoformat()}]}


def telemetry(room_state="20.2"):
    def st(eid, value, age):
        return HAState(entity_id=eid, state=value, attributes={}, last_updated=NOW - timedelta(minutes=age))
    tel = HATelemetryProvider(client=None)
    tel.last_states = {e: SimpleNamespace(platform=p) for e, p in (("sensor.room", "mypyllant"), ("sensor.flow", "mypyllant"), ("sensor.other", "mqtt"))}
    tel.live_states = {s.entity_id: s for s in (st("sensor.room", room_state, 100), st("sensor.flow", "38", 4), st("sensor.other", "1", 0))}
    return tel


def test_steady_room_is_known_by_its_integration_still_reporting():
    assert telemetry().source_seen_at("sensor.room") == NOW - timedelta(minutes=4)  # not the other integration's reading


def test_a_dead_room_sensor_is_not_rescued():
    assert telemetry("unavailable").source_seen_at("sensor.room") is None
    assert telemetry().source_seen_at("sensor.unknown") is None
    tel = telemetry()
    tel.live_states["sensor.flow"].state = "unavailable"
    assert tel.source_seen_at("sensor.room") == NOW - timedelta(minutes=100)


def water(tmp_path):
    settings, _c, adapter = make(tmp_path=tmp_path)
    settings.data_dir, settings.control_dhw_entity = tmp_path, TANK
    adapter.targets[TANK] = 46.0
    return settings, Controller(settings, adapter, property_id=_c.property_id), adapter


def test_hot_water_is_reheated_once_a_night(tmp_path):
    settings, c, adapter = water(tmp_path)
    run(c, settings, reheat(NOW, 60), conf=None, now=NOW)
    assert adapter.targets[TANK] == 51.0 and c.own_dhw_setpoint(51.0, NOW) == 46.0  # the plan never sees our own raise as the target
    end = NOW + timedelta(minutes=61)
    run(c, settings, reheat(NOW, 60), conf=None, now=end)
    assert adapter.targets[TANK] == 46.0 and c.dhw_reheated(end)
    assert not c.dhw_reheated(NOW + timedelta(hours=8))  # a new night from 07:00
    inp = heavy_house(cheap_nights, dhw_setpoint_c=46.0, dhw_tank_c=47.0)
    assert schedule_hot_water(inp, NOW)
    inp.dhw_reheated = True
    assert not schedule_hot_water(inp, NOW)
    inp.dhw_tank_c = 37.0
    assert schedule_hot_water(inp, NOW)


def test_reheat_ending_just_after_seven_does_not_count_for_the_next_night(tmp_path):
    settings, c, _ = water(tmp_path)
    start = NOW + timedelta(hours=6)
    run(c, settings, reheat(start, 60), conf=None, now=start)
    run(c, settings, reheat(start, 60), conf=None, now=start + timedelta(minutes=62))
    assert not c.dhw_reheated(NOW + timedelta(hours=23))


def test_restart_in_the_middle_of_a_reheat_puts_the_target_back(tmp_path):
    settings, c, adapter = water(tmp_path)
    run(c, settings, reheat(NOW, 60), conf=None, now=NOW)
    again = Controller(settings, adapter, property_id=c.property_id)
    run(again, settings, reheat(NOW, 60), conf=None, now=NOW + timedelta(minutes=70))
    assert adapter.targets[TANK] == 46.0 and not again.dhw_holding
