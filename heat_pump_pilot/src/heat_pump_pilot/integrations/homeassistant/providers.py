"""Providers that read canonical signals out of Home Assistant.

``HATelemetryProvider`` covers the Vaillant (mypyllant), Huawei and misc sensors
through a signal mapping. ``HAOctopusTariffProvider``, ``HAWeatherProvider`` and
``HASolcastProvider`` read the respective HA integrations' entities.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ...domain import (
    CapabilityReport,
    Dispatch,
    DispatchKind,
    Measurement,
    Provenance,
    Quality,
    RateInterval,
    SIGNAL_CATALOGUE,
    Signal,
    freshness_class,
    SolarPoint,
    StandingCharge,
    TariffSnapshot,
    WeatherPoint,
)
from ...timeutils import LONDON
from ..base import ProviderHealth
from .client import HAClient, HAState
from .discovery import carries, discover_capabilities, manual_candidates, vaillant_reading

log = logging.getLogger(__name__)


@dataclass
class MappedSignal:
    signal: Signal
    entity_id: str
    unit_scale: float
    quality: Quality
    provenance: Provenance
    # The integration's own hourly statistic for this reading, when it writes one. It then replaces the
    # sensor as the source: every figure is in its own hour, and late or missed hours are filled in.
    hourly_id: str | None = None


def mapping_from_report(report: CapabilityReport) -> list[MappedSignal]:
    """Turn a capability report into a concrete mapping (available signals only)."""
    out = []
    for cap in report.capabilities:
        if not cap.source_ref or not (cap.status == "available" or cap.mapped_while_unavailable):
            continue
        spec = SIGNAL_CATALOGUE[cap.signal]
        scale = cap.unit_scale if cap.unit_scale is not None else (spec.unit_scale.get(cap.unit or "", 1.0) if spec.unit_scale else 1.0)
        prov = Provenance.HOME_ASSISTANT
        eid = cap.source_ref
        if "octopus" in eid:
            prov = Provenance.OCTOPUS_HA
        elif "openweathermap" in eid:
            prov = Provenance.OPENWEATHER_HA
        elif any(k in eid for k in ("arotherm", "glendale", "vaillant", "circuit_0", "domestic_hot_water")):
            prov = Provenance.VAILLANT_MYPYLLANT
        elif any(k in eid for k in ("inverter", "batter", "power_meter")):
            prov = Provenance.HUAWEI_SOLAR_HA
        out.append(MappedSignal(cap.signal, eid, scale, cap.quality, prov))
    return out


def override_scale(signal: Signal, saved_scale: float | None, unit: str | None) -> tuple[float, str]:
    """The conversion factor for a sensor the person chose, and a note if it changed.

    The factor saved when the sensor was chosen is used, whatever the entity looks like at start-up:
    an unavailable entity can arrive with no unit, which once turned 342 W into 342 kW (issue #4).
    Only a unit that is present, convertible and gives a different factor overrides it, because that
    is positive evidence the sensor's unit was changed in Home Assistant since it was chosen.
    """
    spec = SIGNAL_CATALOGUE[signal]
    saved = 1.0 if saved_scale is None else float(saved_scale)
    if not spec.unit_scale or not unit or unit not in spec.unit_scale:
        return saved, ""
    live = spec.unit_scale[unit]
    if abs(live - saved) > 1e-12:
        return live, f"; its unit is now {unit}, so readings are converted for {unit}"
    return saved, ""


def apply_overrides(report: CapabilityReport, overrides: dict[str, dict[str, Any]], states: dict[str, HAState] | None = None) -> CapabilityReport:
    """Replace discovered sources with user-confirmed ones.

    ``overrides`` maps signal -> {source_ref, unit_scale, quality}: what was saved when the person chose
    the sensor. The saved factor and quality are used, not re-derived from the entity's current state.
    """
    if not overrides:
        return report
    caps = []
    for cap in report.capabilities:
        o = overrides.get(cap.signal.value)
        if not o:
            caps.append(cap)
            continue
        st = (states or {}).get(o["source_ref"])
        live = st.is_live if st else True
        unit = st.unit if st else None
        scale, unit_note = override_scale(cap.signal, o.get("unit_scale"), unit)
        spec = SIGNAL_CATALOGUE[cap.signal]
        fallback = spec.default_quality if spec.default_quality != Quality.UNAVAILABLE else Quality.SENSOR
        try:
            quality = Quality(o.get("quality") or fallback.value)
        except ValueError:
            quality = fallback
        if quality == Quality.UNAVAILABLE:  # a chosen sensor is never "unavailable" quality; its state says whether it is live
            quality = fallback
        # a user's choice is always mapped, even while the entity is unavailable, so it recovers on its own
        caps.append(cap.model_copy(update={"source_ref": o["source_ref"], "unit": unit or cap.unit, "unit_scale": scale,
                                           "quality": quality, "status": "available", "confidence": 1.0,
                                           "notes": "chosen by you" + unit_note + ("" if live else f"; state is currently {st.state}")}))
    return report.model_copy(update={"capabilities": caps})


def measurement_from_state(m: MappedSignal, state: HAState, now: datetime) -> Measurement | None:
    spec = SIGNAL_CATALOGUE[m.signal]
    ts = state.last_updated or now
    if not state.is_live:
        return None
    if spec.kind.value == "state":
        txt = state.state
        val = 1.0 if txt in ("on", "true", "True") else 0.0 if txt in ("off", "false", "False") else None
        return Measurement(signal=m.signal, ts=ts, value=val, text=txt, quality=m.quality,
                           provenance=m.provenance, source_ref=state.entity_id)
    val = state.as_float()
    if val is None:
        return None
    return Measurement(signal=m.signal, ts=ts, value=val * m.unit_scale, quality=m.quality,
                       provenance=m.provenance, source_ref=state.entity_id)


class HATelemetryProvider:
    name = "home_assistant_telemetry"

    def __init__(self, client: HAClient, mapping: list[MappedSignal] | None = None):
        self.client = client
        self.mapping = mapping or []
        self._last_ok: datetime | None = None
        self._last_error: str | None = None

    overrides: dict[str, dict[str, Any]] | None = None

    async def discover(self) -> CapabilityReport:
        states = await self.client.states_with_registry()
        entries = await self.client.config_entries()
        report = discover_capabilities(states, entries)
        self.last_states = {s.entity_id: s for s in states}
        self.last_candidates = {sig.value: rows for sig, rows in manual_candidates(states).items()}
        report = apply_overrides(report, self.overrides or {}, self.last_states)
        self.mapping = mapping_from_report(report)
        try:
            self._hourly_ids = {x["statistic_id"] for x in await self.client.statistic_ids() if x.get("source") == "mypyllant"}
        except Exception as exc:  # noqa: BLE001  (older Home Assistant, or a client without it: use the sensors)
            log.warning("could not list hourly statistics, using the sensors instead: %s", exc)
            self._hourly_ids = set()
        self._attach_hourly()
        return report

    async def refresh_choices(self) -> None:
        """Bring the mapping dropdown up to date with Home Assistant, so sensors added since the add-on started can
        be chosen. Only the choices change: which sensors are in use stays as discovery and the person left it."""
        states = await self.client.states_with_registry()
        self.choice_states = {s.entity_id: s for s in states}
        self.last_candidates = {sig.value: rows for sig, rows in manual_candidates(states).items()}

    _hourly_ids: set[str] = set()

    def _attach_hourly(self) -> None:
        for mp in self.mapping:
            st = self.last_states.get(mp.entity_id)
            if st is None or st.platform != "mypyllant" or not st.unique_id or SIGNAL_CATALOGUE[mp.signal].unit != "kWh":
                continue
            sid = f"mypyllant:{st.unique_id}".lower().replace("-", "_")  # how the integration builds it
            mp.hourly_id = sid if sid in self._hourly_ids else None

    def labels_changed(self) -> bool:
        """Has a mapped myVAILLANT sensor started reporting something else since discovery?"""
        live = getattr(self, "live_states", None) or {}
        for mp in self.mapping:
            was, now = self.last_states.get(mp.entity_id) if hasattr(self, "last_states") else None, live.get(mp.entity_id)
            if was is None or now is None or was.platform != "mypyllant":
                continue
            before = vaillant_reading(HAState(was.entity_id, "", was.attributes, platform="mypyllant"))
            after = vaillant_reading(HAState(now.entity_id, "", now.attributes, platform="mypyllant"))
            if before and after and before != after:
                return True
        return False

    def mislabelled(self, signal: Signal, source_ref: str) -> bool:
        """Is *source_ref* a myVAILLANT entity that does not carry *signal*, whatever its id says?"""
        entity_id = source_ref.split("#", 1)[0]
        st = getattr(self, "last_states", {}).get(entity_id)
        if st is None or vaillant_reading(st) is None or any(mp.signal == signal and mp.entity_id == entity_id for mp in self.mapping):
            return False
        return not carries(st, SIGNAL_CATALOGUE[signal])

    async def read_hourly(self, start: datetime, end: datetime) -> dict[Signal, list[Measurement]]:
        """The integration's hourly statistics, as running totals in kWh stamped at the end of each hour."""
        wanted = {mp.hourly_id: mp for mp in self.mapping if mp.hourly_id}
        out: dict[Signal, list[Measurement]] = {mp.signal: [] for mp in wanted.values()}
        t = start
        while wanted and t < end:
            upto = min(t + timedelta(days=14), end)
            part = await self.client.statistics(list(wanted), t, upto, period="hour", types=("sum",), units={"energy": "kWh"})
            for sid, rows in part.items():
                mp = wanted[sid]
                for row in rows:
                    t0 = row["start"]
                    t0 = datetime.fromtimestamp(t0 / 1000, tz=timezone.utc) if isinstance(t0, (int, float)) else datetime.fromisoformat(t0)
                    if row.get("sum") is None or t0 + timedelta(hours=1) > end:  # an hour still running is not final
                        continue
                    out[mp.signal].append(Measurement(signal=mp.signal, ts=t0 + timedelta(hours=1), value=float(row["sum"]), quality=mp.quality,
                                                      provenance=mp.provenance, source_ref=f"{mp.entity_id}#hourly"))
            t = upto
        return out

    def _heating_device(self) -> str | None:
        """The myVAILLANT unique id behind the heat delivered for heating, which names the home and the heat pump."""
        for mp in self.mapping:
            st = getattr(self, "last_states", {}).get(mp.entity_id)
            if mp.signal == Signal.HP_HEAT_HEATING_KWH and st is not None and st.platform == "mypyllant" and st.unique_id:
                return st.unique_id.lower().replace("-", "_")
        return None

    def can_fetch_history(self) -> bool:
        return self._heating_device() is not None

    async def vaillant_days(self, start: date, end: date) -> dict[str, float]:
        """Heat delivered for heating on each day, in kWh, from Vaillant itself. At most 60 days at a time."""
        uid = self._heating_device()
        if uid is None:
            return {}
        r = await asyncio.wait_for(self.client.service_response("mypyllant", "export", {
            "data": True, "resolution": "DAY", "start": f"{start} 00:00:00", "end": f"{end} 00:00:00"}), 300)
        devices = r.get("export") or []
        same = lambda x: str(x or "-").lower().replace("-", "_") in uid  # noqa: E731
        homes = {d["device"]["system_id"] for d in devices if same(d["device"].get("device_uuid"))}  # an account can hold several homes
        out: dict[str, float] = {}
        for d in devices:
            if d["device"]["system_id"] not in homes:
                continue
            for series in d["data"]:
                if (series.get("operation_mode"), series.get("energy_type")) == ("HEATING", "HEAT_GENERATED"):
                    for b in series["data"]:
                        if b.get("value") is not None:
                            day = datetime.fromisoformat(b["start_date"]).astimezone(LONDON).date().isoformat()
                            out[day] = round(out.get(day, 0.0) + float(b["value"]) / 1000.0, 3)
        return out

    async def vaillant_hours(self, start: date, end: date) -> dict[str, list[float]]:
        """[heat for heating, heat for hot water] in kWh for each hour (UTC), from Vaillant itself. At most 3 days at a time."""
        uid = self._heating_device()
        if uid is None:
            return {}
        r = await asyncio.wait_for(self.client.service_response("mypyllant", "export", {
            "data": True, "resolution": "HOUR", "start": f"{start} 00:00:00", "end": f"{end} 00:00:00"}), 300)
        devices = r.get("export") or []
        same = lambda x: str(x or "-").lower().replace("-", "_") in uid  # noqa: E731
        homes = {d["device"]["system_id"] for d in devices if same(d["device"].get("device_uuid"))}
        out: dict[str, list[float]] = {}
        for d in devices:
            if d["device"]["system_id"] not in homes:
                continue
            for series in d["data"]:
                use = {"HEATING": 0, "DOMESTIC_HOT_WATER": 1}.get(series.get("operation_mode"))
                if use is None or series.get("energy_type") != "HEAT_GENERATED":
                    continue
                for b in series["data"]:
                    if b.get("value") is not None:
                        h = datetime.fromisoformat(b["start_date"]).astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0).isoformat()
                        out.setdefault(h, [0.0, 0.0])[use] += float(b["value"]) / 1000.0
        return {h: [round(x, 3) for x in v] for h, v in out.items()}

    def set_overrides(self, overrides: dict[str, dict[str, Any]], report: CapabilityReport | None = None) -> CapabilityReport | None:
        """Apply new overrides to the last report without a round trip to Home Assistant."""
        self.overrides = overrides
        if report is None:
            return None
        report = apply_overrides(report, overrides, getattr(self, "last_states", None))
        self.mapping = mapping_from_report(report)
        if hasattr(self, "last_states"):
            self._attach_hourly()
        return report

    async def read_measurements(self) -> list[Measurement]:
        now = datetime.now(tz=timezone.utc)
        try:
            states = {s.entity_id: s for s in await self.client.states()}
            self.live_states = states  # every entity with attributes, as read this cycle (Predbat's plan lives here)
            self._last_ok = now
            self._last_error = None
        except Exception as exc:  # noqa: BLE001
            self._last_error = str(exc)
            raise
        out = []
        confirmed = getattr(self, "_confirmed", None)
        if confirmed is None:
            confirmed = self._confirmed = {}
        for m in self.mapping:
            st = states.get(m.entity_id)
            if st is None or m.hourly_id:  # hourly figures come from read_hourly, never from the sensor as well
                continue
            meas = measurement_from_state(m, st, now)
            if meas:
                out.append(meas)
                beat = self._confirmation(m, st, now, confirmed)
                if beat is not None:
                    out.append(beat)
        return out

    CONFIRM_EVERY = timedelta(minutes=30)
    QUIET_AFTER = timedelta(hours=2)

    def _confirmation(self, m, st, now: datetime, confirmed: dict[str, datetime]) -> Measurement | None:
        """A reading that repeats an unchanged value, so a steady temperature or a setting that holds
        for days is not mistaken for a gap. Home Assistant stores nothing new while a value is
        unchanged. Telemetry is confirmed only by Home Assistant's own last_reported; settings and
        flags also by their integration still being active. Counters are never repeated."""
        cls = freshness_class(m.signal)
        if cls == "counter" or st.last_updated is None:
            return None
        at = st.last_reported if st.last_reported and st.last_reported > st.last_updated else None
        if at is None and cls == "setting" and self.integration_active(getattr(self.last_states.get(st.entity_id), "platform", None) if hasattr(self, "last_states") else None, now):
            at = now
        if at is None or at - st.last_updated < self.CONFIRM_EVERY:
            return None
        if at - confirmed.get(st.entity_id, st.last_updated) < self.CONFIRM_EVERY:
            return None
        confirmed[st.entity_id] = at
        beat = measurement_from_state(m, st, at)
        return beat.model_copy(update={"ts": at}) if beat else None

    def seen_at(self, st) -> datetime | None:
        stamps = [t for t in (st.last_updated, st.last_reported) if t is not None]
        return max(stamps) if stamps else None

    def source_seen_at(self, entity_id: str | None) -> datetime | None:
        """When the integration behind this entity last wrote anything. Home Assistant gives a steady reading no new
        time, so a room that holds its temperature is told from a dead sensor by its neighbours still changing."""
        entity_id = (entity_id or "").split("#", 1)[0]
        known, live = getattr(self, "last_states", None) or {}, getattr(self, "live_states", None) or {}
        platform = getattr(known.get(entity_id), "platform", None)
        gone = (None, "unknown", "unavailable")
        if not platform or getattr(live.get(entity_id), "state", None) in gone:
            return None
        mine = [live[eid] for eid, st in known.items() if getattr(st, "platform", None) == platform and eid in live]
        stamps = [t for t in (self.seen_at(st) for st in mine if st.state not in gone) if t is not None]
        return max(stamps) if stamps else None

    def integration_active(self, platform: str | None, now: datetime) -> bool | None:
        """Whether any entity of this integration was written in the last two hours. ``None`` when unknown."""
        if not platform or not hasattr(self, "last_states") or not getattr(self, "live_states", None):
            return None
        ids = [eid for eid, st in self.last_states.items() if st.platform == platform]
        stamps = [self.seen_at(self.live_states[eid]) for eid in ids if eid in self.live_states]
        stamps = [t for t in stamps if t is not None]
        return bool(stamps) and now - max(stamps) <= self.QUIET_AFTER

    async def read_history(self, start: datetime, end: datetime) -> list[Measurement]:
        """Hourly long-term statistics: counters and means.

        A statistics row's ``state`` is the counter's last value *within* the hour,
        so it is stamped at the end of the hour. Stamping it at the start made the
        counter look as if it ran backwards whenever live readings were interleaved,
        which the accounting then mistook for a meter reset. Means are stamped at
        the middle of the hour.
        """
        ids = [m.entity_id for m in self.mapping if not m.hourly_id]
        stats: dict[str, list[dict[str, Any]]] = {}
        chunk = timedelta(days=14)
        t = start
        while t < end:  # keep each websocket reply small enough for long backfills
            part = await self.client.statistics(ids, t, min(t + chunk, end), period="hour")
            for eid, rows in part.items():
                stats.setdefault(eid, []).extend(rows)
            t += chunk
        by_id = {m.entity_id: m for m in self.mapping if not m.hourly_id}
        now = datetime.now(tz=timezone.utc)
        out: list[Measurement] = []

        def _ts(v) -> datetime:
            return datetime.fromtimestamp(v / 1000, tz=timezone.utc) if isinstance(v, (int, float)) else datetime.fromisoformat(v)

        for eid, rows in stats.items():
            m = by_id[eid]
            spec = SIGNAL_CATALOGUE[m.signal]
            for row in rows:
                t0 = _ts(row["start"])
                t1 = _ts(row["end"]) if row.get("end") is not None else t0 + timedelta(hours=1)
                if spec.kind.value == "cumulative":
                    # "sum" is Home Assistant's own running total across daily resets; "state" restarts
                    # every midnight for myVAILLANT's daily figures, so "sum" is the series to difference.
                    val = row.get("sum") if row.get("sum") is not None else row.get("state")
                    ts = min(t1, now)
                else:
                    val = row.get("mean")
                    ts = t0 + (t1 - t0) / 2
                if val is None:
                    continue
                # statistics rows carry their own source tag: they may sit on a different baseline
                # from the live sensor (HA restates and re-bases long-term statistics), so they
                # must never be differenced against live readings.
                tag = "#statistics_sum" if spec.kind.value == "cumulative" and row.get("sum") is not None else "#statistics"
                out.append(Measurement(signal=m.signal, ts=ts, value=float(val) * m.unit_scale,
                                       quality=m.quality, provenance=m.provenance, source_ref=f"{eid}{tag}"))
        return out

    async def health(self) -> ProviderHealth:
        try:
            await self.client.ping()
            return ProviderHealth(self.name, True, self._last_ok, None, {"mapped_signals": len(self.mapping)})
        except Exception as exc:  # noqa: BLE001
            return ProviderHealth(self.name, False, self._last_ok, str(exc))


# ----------------------------------------------------------------------------
# Octopus (BottlecapDave integration) read via HA entities


def _parse_dt(v: str) -> datetime:
    return datetime.fromisoformat(v).astimezone(timezone.utc)


def parse_rate_event(state: HAState, tariff_code: str, is_export: bool = False) -> list[RateInterval]:
    rates = state.attributes.get("rates") or []
    out = []
    for r in rates:
        out.append(
            RateInterval(
                start=_parse_dt(r["start"]),
                end=_parse_dt(r["end"]),
                rate_p_per_kwh=round(float(r["value_inc_vat"]) * 100.0, 4),
                tariff_code=tariff_code,
                is_export=is_export,
                is_intelligent_adjusted=bool(r.get("is_intelligent_adjusted", False)),
                is_capped=bool(r.get("is_capped", False)),
                provenance=Provenance.OCTOPUS_HA,
            )
        )
    return out


def parse_dispatches(state: HAState, observed_at: datetime) -> list[Dispatch]:
    a = state.attributes
    out: list[Dispatch] = []
    for kind, key in ((DispatchKind.PLANNED, "planned_dispatches"), (DispatchKind.COMPLETED, "completed_dispatches"), (DispatchKind.STARTED, "started_dispatches")):
        for d in a.get(key) or []:
            out.append(
                Dispatch(
                    kind=kind,
                    start=_parse_dt(d["start"]),
                    end=_parse_dt(d["end"]),
                    charge_kwh=abs(float(d["charge_in_kwh"])) if d.get("charge_in_kwh") is not None else None,
                    source=d.get("source"),
                    location=d.get("location"),
                    observed_at=observed_at,
                )
            )
    return out


class HAOctopusTariffProvider:
    name = "octopus_via_home_assistant"

    def __init__(self, client: HAClient):
        self.client = client
        self._last_ok: datetime | None = None
        self._last_error: str | None = None

    @staticmethod
    def _find(states: dict[str, HAState], suffix: str, must: tuple[str, ...] = ()) -> HAState | None:
        for eid, s in states.items():
            if eid.endswith(suffix) and all(m in eid for m in must):
                return s
        return None

    async def snapshot(self) -> TariffSnapshot:
        now = datetime.now(tz=timezone.utc)
        states = {s.entity_id: s for s in await self.client.states() if s.entity_id.startswith(("sensor.octopus_energy", "event.octopus_energy", "binary_sensor.octopus_energy"))}
        imp = next((s for eid, s in states.items() if eid.endswith("_current_rate") and "export" not in eid), None)
        if imp is None:
            raise RuntimeError("No electricity prices found. With Octopus, set up the Octopus Energy integration; with any other supplier, enter your prices on the Settings tab.")
        tariff = imp.attributes.get("tariff", "unknown")
        exp = next((s for eid, s in states.items() if eid.endswith("_export_current_rate")), None)
        rates: list[RateInterval] = []
        for suffix in ("_previous_day_rates", "_current_day_rates", "_next_day_rates"):
            ev = next((s for eid, s in states.items() if eid.endswith(suffix) and "export" not in eid), None)
            if ev:
                rates.extend(parse_rate_event(ev, tariff))
            if exp:
                evx = next((s for eid, s in states.items() if eid.endswith("_export" + suffix)), None)
                if evx:
                    rates.extend(parse_rate_event(evx, exp.attributes.get("tariff", "export"), is_export=True))
        sc = next((s for eid, s in states.items() if eid.endswith("_current_standing_charge") and "export" not in eid), None)
        standing = []
        if sc and sc.as_float() is not None:
            standing.append(StandingCharge(
                start=_parse_dt(sc.attributes["start"]) if sc.attributes.get("start") else now,
                end=_parse_dt(sc.attributes["end"]) if sc.attributes.get("end") else None,
                pence_per_day=round(sc.as_float() * 100.0, 4), tariff_code=tariff))
        dispatches: list[Dispatch] = []
        for eid, s in states.items():
            if eid.endswith("_intelligent_dispatching") and s.is_live:
                dispatches.extend(parse_dispatches(s, now))
        self._last_ok = now
        region = tariff.rsplit("-", 1)[-1] if "-" in tariff else None
        product = tariff[len("E-1R-"):-2] if tariff.startswith("E-1R-") else None
        return TariffSnapshot(observed_at=now, import_tariff_code=tariff,
                              export_tariff_code=exp.attributes.get("tariff") if exp else None,
                              region=region, product=product, rates=rates,
                              standing_charges=standing, dispatches=dispatches)

    async def rate_history(self, start: datetime, end: datetime) -> list[RateInterval]:
        # The HA integration exposes only previous/current/next day; history accrues
        # through regular polling. The direct Octopus API client fills this in when configured.
        return []

    async def metered_intervals(self) -> list[tuple[datetime, datetime, float]]:
        """Half-hourly metered import from the Octopus integration's accumulative consumption
        sensors (smart meter data for yesterday, Home Mini data for today). The best whole-home
        series there is: metered, half-hourly, no counter arithmetic."""
        states = {s.entity_id: s for s in await self.client.states() if s.entity_id.startswith("sensor.octopus_energy_electricity")}
        out: list[tuple[datetime, datetime, float]] = []
        for eid, s in states.items():
            if "export" in eid or not (eid.endswith("_previous_accumulative_consumption") or eid.endswith("_current_accumulative_consumption")):
                continue
            for c in s.attributes.get("charges") or []:
                try:
                    out.append((_parse_dt(c["start"]), _parse_dt(c["end"]), float(c["consumption"])))
                except (KeyError, TypeError, ValueError):
                    continue
        return out

    async def health(self) -> ProviderHealth:
        return ProviderHealth(self.name, self._last_error is None, self._last_ok, self._last_error)


# ----------------------------------------------------------------------------
# Weather and solar via HA


# weather entity supported_features bits (WeatherEntityFeature)
_FORECAST_HOURLY = 2


def pick_weather_entity(states: list[HAState], preferred: str | None = None) -> str | None:
    """The weather entity to read forecasts from.

    *preferred* wins if it exists. Otherwise a live ``weather.*`` entity that offers hourly
    forecasts, the pilot's ``weather.weather_forecast`` first, then by name for a stable choice.
    """
    weather = [s for s in states if s.domain == "weather" and not s.disabled]
    if preferred and any(s.entity_id == preferred for s in weather):
        return preferred

    def rank(s: HAState) -> tuple:
        hourly = bool(int(s.attributes.get("supported_features") or 0) & _FORECAST_HOURLY)
        return (not s.is_live, not hourly, s.entity_id != "weather.weather_forecast", s.entity_id)

    weather.sort(key=rank)
    return weather[0].entity_id if weather else None


class HAWeatherProvider:
    name = "weather_via_home_assistant"

    def __init__(self, client: HAClient, entity_id: str | None = None):
        self.client = client
        self.preferred = entity_id  # None: pick automatically
        self.entity_id: str | None = entity_id
        self._last_ok: datetime | None = None
        self._last_error: str | None = None

    async def _resolve(self) -> str:
        self.entity_id = pick_weather_entity(await self.client.states(), self.preferred)
        if not self.entity_id:
            self._last_error = ("No weather entity found in Home Assistant. Add a weather integration "
                                "with hourly forecasts (for example Met.no or OpenWeatherMap).")
            raise RuntimeError(self._last_error)
        return self.entity_id

    async def forecast(self, hours: int = 48) -> list[WeatherPoint]:
        now = datetime.now(tz=timezone.utc)
        entity_id = await self._resolve()
        try:
            rows = await self.client.weather_forecast(entity_id, "hourly")
        except Exception as exc:
            self._last_error = f"{entity_id} gave no hourly forecast: {exc}"
            raise RuntimeError(self._last_error) from exc
        out = []
        for r in rows[:hours]:
            out.append(WeatherPoint(
                issued_at=now, valid_at=_parse_dt(r["datetime"]), temperature_c=float(r["temperature"]),
                wind_speed_ms=_wind_ms(r.get("wind_speed"), r.get("wind_speed_unit")),
                humidity_pct=r.get("humidity"), cloud_cover_pct=r.get("cloud_coverage"),
                condition=r.get("condition"), provenance=Provenance.OPENWEATHER_HA))
        self._last_ok = now
        self._last_error = None
        return out

    async def observation(self) -> WeatherPoint | None:
        now = datetime.now(tz=timezone.utc)
        states = {s.entity_id: s for s in await self.client.states()}
        w = states.get(self.entity_id or pick_weather_entity(list(states.values()), self.preferred) or "")
        if not w or not w.is_live:
            return None
        a = w.attributes
        return WeatherPoint(issued_at=now, valid_at=now, temperature_c=float(a["temperature"]),
                            wind_speed_ms=_wind_ms(a.get("wind_speed"), a.get("wind_speed_unit")),
                            humidity_pct=a.get("humidity"), cloud_cover_pct=a.get("cloud_coverage"),
                            condition=w.state, quality=Quality.SENSOR, provenance=Provenance.OPENWEATHER_HA)

    async def health(self) -> ProviderHealth:
        return ProviderHealth(self.name, self._last_error is None, self._last_ok, self._last_error,
                              details={"entity_id": self.entity_id})


def _wind_ms(v: Any, unit: str | None) -> float | None:
    if v is None:
        return None
    v = float(v)
    return {"mph": v * 0.44704, "km/h": v / 3.6, "m/s": v, "kn": v * 0.514444}.get(unit or "m/s", v)


class HASolcastProvider:
    name = "solcast_via_home_assistant"

    def __init__(self, client: HAClient):
        self.client = client
        self._last_ok: datetime | None = None

    async def forecast(self, hours: int = 48) -> list[SolarPoint]:
        now = datetime.now(tz=timezone.utc)
        states = {s.entity_id: s for s in await self.client.states() if s.entity_id.startswith("sensor.solcast_pv_forecast_forecast_")}
        points: list[SolarPoint] = []
        horizon = now + timedelta(hours=hours)
        for key in ("today", "tomorrow", "day_3"):
            s = states.get(f"sensor.solcast_pv_forecast_forecast_{key}")
            if not s:
                continue
            for row in s.attributes.get("detailedForecast") or []:
                ps = _parse_dt(row["period_start"])
                if ps < now - timedelta(hours=1) or ps > horizon:
                    continue
                points.append(SolarPoint(issued_at=now, period_start=ps, period_minutes=30,
                                         pv_estimate_kw=float(row["pv_estimate"]),
                                         pv_estimate10_kw=row.get("pv_estimate10"),
                                         pv_estimate90_kw=row.get("pv_estimate90"),
                                         provenance=Provenance.SOLCAST_HA))
        self._last_ok = now
        return points

    async def health(self) -> ProviderHealth:
        return ProviderHealth(self.name, True, self._last_ok)
