"""One Vaillant account can hold two homes. Every reading must come from the same one."""

import pytest

from heat_pump_pilot.domain import Signal
from heat_pump_pilot.integrations.homeassistant.client import HAState
from heat_pump_pilot.integrations.homeassistant.discovery import discover_capabilities

ENERGY = [f"{k} {m}" for k in ("Consumed Electrical Energy", "Earned Environment Energy", "Heat Generated") for m in ("Domestic Hot Water", "Heating")]


def _home(slug: str, sys: str, dev: str, product: str) -> list[HAState]:
    uid = f"mypyllant_{sys}-0000-4000-8000-000000000000"
    temp = {"unit_of_measurement": "°C", "device_class": "temperature"}
    out = [HAState(f"climate.{slug}_zone_1_circuit_0_climate", "auto", {"friendly_name": slug}, platform="mypyllant", unique_id=f"{uid}_zone_0_climate"),
           HAState(f"sensor.{slug}_zone_1_circuit_0_current_temperature", "20", temp, platform="mypyllant", unique_id=f"{uid}_zone_0_current_temperature"),
           HAState(f"sensor.account_{slug}_outdoor_temperature", "5", temp, platform="mypyllant", unique_id=f"{uid}_home_outdoor_temperature")]
    for i, name in enumerate(ENERGY):
        out.append(HAState(f"sensor.{slug}_device_1_{product}_{name}".lower().replace(" ", "_"), "1", {"unit_of_measurement": "Wh", "device_class": "energy"},
                           platform="mypyllant", original_name=name, unique_id=f"{uid}_{dev}_{i}_1"))
    return out


@pytest.mark.parametrize("here,want", [("Hill Farm", "hill_farm"), ("The Cottage", "the_cottage")])
@pytest.mark.parametrize("flip", [False, True])
def test_every_reading_comes_from_the_home_named_like_home_assistant(here, want, flip):
    homes = _home("hill_farm", "11111111", "dev-a", "arotherm_pro"), _home("the_cottage", "22222222", "dev-b", "arotherm_plus")
    states = [*homes[flip], *homes[not flip], HAState("zone.home", "0", {"friendly_name": here})]
    report = discover_capabilities(states)
    got = {c.signal: c.source_ref for c in report.capabilities if c.source_ref}
    assert {Signal.INDOOR_TEMPERATURE, Signal.OUTDOOR_TEMPERATURE, Signal.HP_ELEC_HEATING_KWH, Signal.HP_HEAT_DHW_KWH} <= set(got)
    assert all(want in ref for ref in got.values()), got
    assert any("2 homes" in w and want in w for w in report.warnings)


def test_one_home_is_not_mentioned():
    assert not any("homes" in w for w in discover_capabilities(_home("hill_farm", "11111111", "dev-a", "arotherm_pro")).warnings)
