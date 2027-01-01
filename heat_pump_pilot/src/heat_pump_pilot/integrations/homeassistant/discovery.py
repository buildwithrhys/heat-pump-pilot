"""Automated capability discovery from a Home Assistant state dump.

Pure functions: give them a list of ``HAState`` and they return proposals.
This is what makes the capability report factual rather than assumed, and it
is the basis of the entity-mapping UI (the user confirms or overrides).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Iterable

from ...domain import (
    CapabilityReport,
    DiscoveredCapability,
    Provenance,
    Quality,
    SIGNAL_CATALOGUE,
    Signal,
    SignalSpec,
)
from ...domain.signals import SignalKind
from .client import HAState

# Platforms we know how to interpret, mapped to provenance labels
KNOWN_PLATFORMS: dict[str, Provenance] = {
    "mypyllant": Provenance.VAILLANT_MYPYLLANT,
    "octopus_energy": Provenance.OCTOPUS_HA,
    "openweathermap": Provenance.OPENWEATHER_HA,
    "solcast_solar": Provenance.SOLCAST_HA,
    "huawei_solar": Provenance.HUAWEI_SOLAR_HA,
}

# Entities that look like a match but must never be used for a signal
_EXCLUDE_SUBSTRINGS = ("forecast_", "model_y_", "tesla_", "inverter_internal", "bms_", "pack_", "device_temperature")
# Home Assistant appends _2, _3 ... to duplicate entity ids; those are stale copies.
_DUPLICATE_SUFFIX = re.compile(r"_\d$")


# What a myVAILLANT energy sensor measures. The integration identifies these sensors by their position in
# Vaillant's list, so when the list changes (cooling added, say) an entity keeps its old id and carries a
# different reading: an aroTHERM plus had heating electricity in "..._earned_environment_energy_domestic_hot_water".
_VAILLANT_READING = re.compile(
    r"(consumed_electrical_energy|consumed_primary_energy|earned_environment_energy|heat_generated)"
    r"_(domestic_hot_water|heating|cooling)(_\d+)?$")


def vaillant_reading(state: HAState) -> str | None:
    """The reading a myVAILLANT energy sensor carries now, from its name rather than its id."""
    if state.platform != "mypyllant":
        return None
    for name in (state.original_name, state.attributes.get("friendly_name")):
        found = _VAILLANT_READING.search(re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_"))
        if found:
            return f"{found[1]}_{found[2]}"
    return None


_HEAT_PUMP_ENERGY = {Signal.HP_ELEC_HEATING_KWH, Signal.HP_ELEC_DHW_KWH, Signal.HP_HEAT_HEATING_KWH,
                     Signal.HP_HEAT_DHW_KWH, Signal.HP_ENV_HEATING_KWH, Signal.HP_ENV_DHW_KWH}


def match_id(state: HAState) -> str:
    """The id to match hints against: the entity id, with its reading corrected to what it reports now."""
    eid = state.entity_id.lower()
    reading = vaillant_reading(state)
    if not reading:
        return eid
    # an id the owner has renamed may not name a reading at all; add it, keeping the device part for the exclusions
    return _VAILLANT_READING.sub(reading, eid) if _VAILLANT_READING.search(eid) else f"{eid}_{reading}"


def _vaillant_device(state: HAState) -> str | None:
    """Which device a myVAILLANT energy sensor belongs to (its unique id is <device>_<reading>_<device number>)."""
    return state.unique_id.rsplit("_", 2)[0] if state.unique_id and vaillant_reading(state) else None


_VAILLANT_HOME = re.compile(r"^mypyllant[_ ]([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I)


def _vaillant_home(state: HAState) -> str | None:
    """Which home a myVAILLANT entity belongs to. One Vaillant account can hold several."""
    found = _VAILLANT_HOME.match(state.unique_id or "") if state.platform == "mypyllant" else None
    return found[1].lower() if found else None


def choose_vaillant_home(states: list[HAState]) -> tuple[str | None, int]:
    """The one home to read, and how many there are. Energy from one house and temperatures from another would
    give a confident but meaningless heat loss. The home named like this Home Assistant wins ("zone.home" carries
    its name), then the one with most entities."""
    homes: dict[str, list[str]] = {}
    for s in states:
        h = _vaillant_home(s)
        if h and not s.disabled:
            homes.setdefault(h, []).append(s.entity_id.lower())
    if len(homes) < 2:
        return None, len(homes)
    here = next((str(s.attributes.get("friendly_name") or "") for s in states if s.entity_id == "zone.home"), "")
    slug = re.sub(r"[^a-z0-9]+", "_", here.lower()).strip("_")
    return max(sorted(homes), key=lambda h: (sum(bool(slug) and slug in e for e in homes[h]), len(homes[h]))), len(homes)


def carries(state: HAState, spec: SignalSpec) -> bool:
    """Does the sensor's current reading match *spec*? Names only: whether it is live or enabled is beside the point."""
    eid = match_id(state)
    return any(h in eid for h in spec.hints) and not any(x in eid for x in spec.exclude)


def compatible(state: HAState, spec: SignalSpec) -> bool:
    """Could *state* carry *spec* at all, whatever its name? (domain, kind and unit only)

    Used to offer every plausible entity for manual mapping, so a name discovery does not
    recognise can still be chosen by hand.
    """
    if state.disabled or state.domain not in spec.domains:
        return False
    is_energy_counter = state.device_class == "energy" or (state.unit or "") in ("Wh", "kWh", "MWh")
    if spec.kind != SignalKind.CUMULATIVE and is_energy_counter:
        return False
    if spec.kind == SignalKind.CUMULATIVE and state.domain == "sensor" and not is_energy_counter and spec.unit == "kWh":
        return False
    if spec.unit_scale and state.unit not in spec.unit_scale:
        return False
    if spec.device_class and state.device_class != spec.device_class and not spec.unit_scale:
        # no unit to go on: the device class is the only evidence this is the right kind of reading
        return False
    return True


def _score(state: HAState, spec: SignalSpec) -> tuple[float, str]:
    """Return (confidence 0..1, note) for mapping *state* to *spec*."""
    eid = match_id(state)
    if any(x in eid for x in _EXCLUDE_SUBSTRINGS) or _DUPLICATE_SUFFIX.search(eid):
        return 0.0, "excluded"
    if state.disabled:
        return 0.0, "disabled"
    if state.domain not in spec.domains:
        return 0.0, f"domain {state.domain} cannot carry this signal"
    if spec.require and not all(r in eid for r in spec.require):
        return 0.0, "missing required anchor"
    if any(x in eid for x in spec.exclude):
        return 0.0, "excluded by signal rule"
    if spec.any_of and state.platform != "mypyllant" and not any(x in eid for x in spec.any_of):
        return 0.0, "nothing says this belongs to a heat pump"
    is_energy_counter = state.device_class == "energy" or (state.unit or "") in ("Wh", "kWh", "MWh")
    if spec.kind != SignalKind.CUMULATIVE and is_energy_counter:
        return 0.0, "energy counter cannot carry an instantaneous or boolean signal"
    if spec.kind == SignalKind.CUMULATIVE and state.domain == "sensor" and not is_energy_counter and spec.unit == "kWh":
        return 0.0, "not an energy counter"
    score = 0.0
    note = ""
    hints = list(spec.hints) + list(spec.platform_hints.get(state.platform or "", ()))
    for rank, hint in enumerate(hints):
        if hint in eid:
            score = 1.0 - rank * 0.12  # earlier (more specific) hints score higher
            note = f"matched hint '{hint}'"
            if eid != state.entity_id.lower():
                note += "; matched on its name, because its entity id describes a different reading"
            break
    if score == 0.0:
        return 0.0, ""
    if spec.device_class and state.device_class and state.device_class != spec.device_class:
        score -= 0.4
        note += f"; device_class {state.device_class} != {spec.device_class}"
    unit = state.unit
    if spec.unit_scale and unit and unit not in spec.unit_scale:
        score -= 0.4
        note += f"; unit {unit} not convertible"
    if spec.accept_units and unit and unit not in spec.accept_units:
        score -= 0.3
    if spec.unit_scale and not unit:
        score -= 0.5
        note += "; no unit"
    if not state.is_live:
        score -= 0.5
        note += f"; state is {state.state}"
    return max(score, 0.0), note


def propose_mappings(states: Iterable[HAState]) -> dict[Signal, list[tuple[HAState, float, str]]]:
    """For each signal, ranked candidate entities (best first)."""
    states = list(states)
    home, _ = choose_vaillant_home(states)
    if home:
        states = [s for s in states if _vaillant_home(s) in (None, home)]
    out: dict[Signal, list[tuple[HAState, float, str]]] = {}
    # Homes differ: an indoor station, a boiler alongside, a second heat pump. All six heat pump figures must come
    # from one device, and only a heat pump takes heat from outside: the one reporting most of those readings wins.
    readings: dict[str, set[str]] = {}
    for s in states:
        dev = _vaillant_device(s)
        if dev and not s.disabled:
            readings.setdefault(dev, set()).add(vaillant_reading(s) or "")
    pumps = {d: len(r) for d, r in readings.items() if any(x.startswith("earned_environment_energy") for x in r)}
    pump = max(sorted(pumps), key=lambda d: pumps[d]) if pumps else None
    for signal, spec in SIGNAL_CATALOGUE.items():
        cands = []
        for s in states:
            sc, note = _score(s, spec)
            if pump and signal in _HEAT_PUMP_ENERGY and _vaillant_device(s) not in (None, pump):
                continue
            if sc > 0:
                cands.append((s, sc, note))
        cands.sort(key=lambda c: c[1], reverse=True)
        out[signal] = cands
    return out


def manual_candidates(states: Iterable[HAState], limit: int = 6, max_others: int = 300) -> dict[Signal, list[tuple[str, float, str]]]:
    """Choices for the mapping dropdown: discovery's ranked matches first, then every other
    entity whose type and unit fit, so the user is never left with an empty list."""
    states = list(states)
    ranked = propose_mappings(states)
    out: dict[Signal, list[tuple[str, float, str]]] = {}
    for signal, spec in SIGNAL_CATALOGUE.items():
        rows = [(st.entity_id, round(sc, 2), note) for st, sc, note in ranked[signal][:limit]]
        seen = {r[0] for r in rows}
        rest = sorted(st.entity_id for st in states if st.entity_id not in seen and compatible(st, spec))
        rows += [(eid, 0.0, "") for eid in rest[:max_others]]
        out[signal] = rows
    return out


def _quality_for(signal: Signal, state: HAState) -> Quality:
    spec = SIGNAL_CATALOGUE[signal]
    plat = state.platform or ""
    if plat == "mypyllant" and spec.unit in ("kWh", "kW", "count", "h"):
        return Quality.MANUFACTURER_ESTIMATED
    if plat in ("octopus_energy", "huawei_solar") and spec.unit in ("kWh", "kW"):
        return Quality.METERED
    return spec.default_quality if spec.default_quality != Quality.UNAVAILABLE else Quality.SENSOR


def discover_capabilities(
    states: Iterable[HAState],
    config_entries: list[dict] | None = None,
    now: datetime | None = None,
) -> CapabilityReport:
    states = list(states)
    now = now or datetime.now(tz=timezone.utc)
    proposals = propose_mappings(states)
    caps: list[DiscoveredCapability] = []
    warnings: list[str] = []

    for signal, spec in SIGNAL_CATALOGUE.items():
        cands = proposals.get(signal, [])
        if not cands:
            caps.append(
                DiscoveredCapability(
                    signal=signal, status="unavailable", quality=Quality.UNAVAILABLE,
                    confidence=0.0, notes="no matching entity",
                )
            )
            continue
        best, conf, note = cands[0]
        status = "available" if (best.is_live and conf >= 0.5) else "degraded"
        # _score takes 0.5 off an entity that is not live. A strong name match (0.8 or more before that
        # penalty) that is merely unavailable right now stays mapped rather than dropped until a restart.
        good_if_live = not best.is_live and conf + 0.5 >= 0.8
        caps.append(
            DiscoveredCapability(
                signal=signal,
                status=status,
                quality=_quality_for(signal, best),
                source_ref=best.entity_id,
                unit=best.unit,
                confidence=round(conf, 2),
                notes=note,
                alternatives=[c[0].entity_id for c in cands[1:4]],
                mapped_while_unavailable=good_if_live,
            )
        )

    # Writable controls we can *see* (not use). Only Vaillant entities count.
    writable = []
    for s in states:
        if (s.platform or "") != "mypyllant":
            continue
        if s.domain in ("number", "switch", "climate", "water_heater", "select"):
            writable.append(
                {
                    "entity_id": s.entity_id,
                    "domain": s.domain,
                    "state": s.state,
                    "min": s.attributes.get("min") or s.attributes.get("min_temp"),
                    "max": s.attributes.get("max") or s.attributes.get("max_temp"),
                    "step": s.attributes.get("step") or s.attributes.get("target_temp_step"),
                    "modes": s.attributes.get("hvac_modes") or s.attributes.get("operation_list"),
                    "presets": s.attributes.get("preset_modes"),
                }
            )

    integrations = []
    platforms_present = {s.platform for s in states if s.platform}
    for plat, prov in KNOWN_PLATFORMS.items():
        n = sum(1 for s in states if s.platform == plat)
        live = sum(1 for s in states if s.platform == plat and s.is_live)
        entry = next((c for c in (config_entries or []) if c.get("domain") == plat), None)
        integrations.append(
            {
                "platform": plat,
                "provenance": prov.value,
                "present": plat in platforms_present,
                "entities": n,
                "live_entities": live,
                "config_state": entry.get("state") if entry else None,
            }
        )

    # Warnings that matter for the thermal model and for safety
    indoor = [c for c in caps if c.signal == Signal.INDOOR_TEMPERATURE]
    if indoor and indoor[0].status == "available":
        alts = [a for a in indoor[0].alternatives]
        if not alts:
            warnings.append("Only one indoor temperature source found; thermal model will be single-zone.")
    for sig in (Signal.HP_COMPRESSOR_ON, Signal.HP_DEFROST_ACTIVE, Signal.RETURN_TEMPERATURE):
        c = next(c for c in caps if c.signal == sig)
        if c.status == "unavailable":
            warnings.append(f"{sig.value} is not exposed by the installation; related analytics will be estimated or omitted.")
    if any(s.platform == "mypyllant" for s in states):
        gone = [c.signal.value for c in caps if c.signal in _HEAT_PUMP_ENERGY and c.status == "unavailable"]
        if gone:
            warnings.append(f"The myVAILLANT integration is not providing {', '.join(gone)}. If you disabled those energy sensors in Home Assistant, enable them again: "
                            "a disabled sensor is not fetched from Vaillant at all.")
    home, n_homes = choose_vaillant_home(states)
    if home:
        zone = next((s for s in states if _vaillant_home(s) == home and s.domain == "climate"), None)
        label = (zone.attributes.get("friendly_name") or zone.entity_id) if zone else "one of them"
        warnings.append(f"Your Vaillant account has {n_homes} homes. Heat Pump Pilot reads only one, never a mixture: {label}. "
                        "To use another, choose its sensors with Change below.")
    ems = next((s for s in states if s.entity_id.endswith("energy_manager_state") and _vaillant_home(s) in (None, home or _vaillant_home(s))), None)
    if ems:
        warnings.append(
            f"Vaillant energy manager state is '{ems.state}'. If EnergyPLUS or EEBUS is switched on, it could act as a competing controller. Heat Pump Pilot stays read-only."
        )

    return CapabilityReport(
        generated_at=now,
        provenance=Provenance.HOME_ASSISTANT,
        capabilities=caps,
        writable_controls=writable,
        integrations=integrations,
        warnings=warnings,
    )
