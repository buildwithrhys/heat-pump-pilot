"""Controlled live optimisation.

Applies the optimiser's plan to the home's climate entity as small setpoint
offsets, and only when every guard passes on every cycle:

1. ``control_enabled`` is true, the operating mode is balanced or max_savings,
   and a climate entity is configured.
2. The plan is model-based (the building model is identified with at least
   50 percent confidence) and the indoor reading is under 30 minutes old.
   Reheating the hot water cylinder in cheap hours needs neither.
3. The occupant has not changed the setpoint themselves in the last
   ``control_override_hours``.
4. The house is not already below the comfort band.

Within the same guards it also follows the plan's heating curve (``control_curve``,
on unless switched off): raised in cheap hours, lowered while the house lives on
stored heat. The home's own curve is written to disk before the first change, so
it can be put back after a crash or a power cut, and every value is limited here
again, whatever the plan says.

If any guard fails while Heat Pump Pilot holds the setpoint, it hands the original
setpoint back and logs why. Every proposal, write, failure and release is
recorded in ``control_execution_log``.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..config import OperatingMode, Settings
from ..db import models as m
from ..db.session import as_utc

log = logging.getLogger("heat_pump_pilot.control")

MODE_OFFSET = {"boost": +1.0, "coast": -1.0, "ease": 0.0, "hold": 0.0, "off": 0.0}
CURVE_MAX_RISE = 0.3
CURVE_MAX_FACTOR = 1.5
CURVE_MIN_FACTOR = 0.7
CURVE_SETTLE = timedelta(minutes=20)  # Home Assistant can show the old value for a while after a change
MIN_BETWEEN_CHANGES = timedelta(minutes=25)


def curve_limits(own: float, entity_min: float | None = None, entity_max: float | None = None) -> tuple[float, float]:
    """The lowest and highest heating curve Heat Pump Pilot may set for a home whose own curve is ``own``."""
    lo, hi = own * CURVE_MIN_FACTOR, min(own + CURVE_MAX_RISE, own * CURVE_MAX_FACTOR)
    lo = max(lo, float(entity_min)) if entity_min is not None else lo
    hi = min(hi, float(entity_max)) if entity_max is not None else hi
    return min(lo, own), max(hi, own)


def curve_options(own: float, step: float, entity_min: float | None = None, entity_max: float | None = None) -> list[float]:
    """Settings within the limits, on the entity's own steps; the home's own curve is left out."""
    lo, hi = curve_limits(own, entity_min, entity_max)
    out, n = [], 1
    while own + n * step <= hi + 1e-9 or own - n * step >= lo - 1e-9:
        out += [round(v, 4) for v in (own - n * step, own + n * step) if lo - 1e-9 <= v <= hi + 1e-9]
        n += 1
        if n > 40:
            break
    return sorted(out)


@dataclass
class ControlDecision:
    acted: bool
    status: str  # idle | holding | released | blocked | failed
    reason: str
    target_c: float | None = None
    previous_c: float | None = None
    mode: str | None = None
    waiting_for: str | None = None  # why the heating is left alone: off | override | trial | learning | plan | reading | cold


@dataclass
class Controller:
    settings: Settings
    adapter: Any
    property_id: int
    baseline_setpoint_c: float | None = None  # the occupant's own setpoint, captured when we take over
    last_commanded_c: float | None = None
    holding: bool = False
    override_until: datetime | None = None
    last_change_at: datetime | None = None
    history: list[ControlDecision] = field(default_factory=list)
    # hot water
    dhw_baseline_c: float | None = None
    dhw_holding: bool = False
    dhw_last_change_at: datetime | None = None
    dhw_done_at: datetime | None = None  # when the last planned reheat finished
    dhw_started_at: datetime | None = None
    # heating curve: {"entity", "own", "commanded", "previous", "at"} while it is away from the home's own value
    curve: dict[str, Any] | None = None
    curve_restored: dict[str, Any] | None = None  # {"entity", "own", "at"} after putting it back
    _curve_wanted: tuple[dict[str, Any], float] | None = None
    # per thermostat, the last target sent: {"to", "was", "at"}. Home Assistant can show the old one for minutes.
    sent: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._load()

    # ------------------------------------------------------------------ what survives a power cut
    @property
    def _hold_path(self) -> Path:
        return Path(self.settings.data_dir) / "control_hold.json"

    def _load(self) -> None:
        try:
            saved = json.loads(self._hold_path.read_text())
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            log.error("could not read %s: %s", self._hold_path, exc)
            return
        self.curve, self.curve_restored = saved.get("curve"), saved.get("curve_restored")
        self.sent = saved.get("sent") or {}
        water = saved.get("water") or {}
        self.dhw_done_at = datetime.fromisoformat(water["done_at"]) if water.get("done_at") else None
        if water.get("own") is not None and water.get("entity") == self.settings.control_dhw_entity:
            self.dhw_holding, self.dhw_baseline_c = True, water["own"]
            self.dhw_started_at = datetime.fromisoformat(water["started_at"]) if water.get("started_at") else None
            self.dhw_last_change_at = self.dhw_started_at
        room = saved.get("room")
        if room and room.get("entity") == self.settings.control_climate_entity:
            self.holding, self.baseline_setpoint_c, self.last_commanded_c = True, room["own"], room["commanded"]

    def _save(self) -> None:
        """Written in full beside the old file, then swapped in, so a power cut leaves one or the other."""
        room = None
        if self.holding and self.baseline_setpoint_c is not None and self.last_commanded_c is not None:
            room = {"entity": self.settings.control_climate_entity, "own": self.baseline_setpoint_c, "commanded": self.last_commanded_c}
        self._hold_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._hold_path.with_suffix(".tmp")
        with open(tmp, "w") as f:
            json.dump({"room": room, "curve": self.curve, "curve_restored": self.curve_restored, "sent": self.sent,
                       "water": {"entity": self.settings.control_dhw_entity, "own": self.dhw_baseline_c if self.dhw_holding else None,
                                 "started_at": self.dhw_started_at.isoformat() if self.dhw_started_at else None,
                                 "done_at": self.dhw_done_at.isoformat() if self.dhw_done_at else None}}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self._hold_path)

    async def _send(self, entity: str, target: float, was: list[float | None], now: datetime) -> None:
        await self.adapter.set_target(entity, target)
        self.sent[entity] = {"to": target, "was": [w for w in was if w is not None], "at": now.isoformat()}

    def _seen(self, entity: str, live: float | None, now: datetime) -> float | None:
        """The target as it really stands. A change just sent counts as made while Home Assistant still shows the old
        value, so a slow reading is never taken for a person at the thermostat, nor our own target for theirs."""
        sent = self.sent.get(entity)
        if live is None or sent is None or now - datetime.fromisoformat(sent["at"]) >= CURVE_SETTLE:
            return live
        return sent["to"] if any(abs(live - w) < 0.05 for w in sent["was"]) else live

    def own_setpoint(self, live: float | None, now: datetime) -> float | None:
        """The target the home chose, whatever the thermostat shows while Heat Pump Pilot has moved it or just put it back."""
        if self.holding and self.baseline_setpoint_c is not None:
            return self.baseline_setpoint_c
        return self._seen(self.settings.control_climate_entity, live, now)

    def own_dhw_setpoint(self, live: float | None, now: datetime) -> float | None:
        if self.dhw_holding and self.dhw_baseline_c is not None:
            return self.dhw_baseline_c
        return self._seen(self.settings.control_dhw_entity, live, now)

    def dhw_reheated(self, now: datetime) -> bool:
        """Whether the planned reheat has already run since the last morning at 07:00."""
        from ..timeutils import LONDON

        if self.dhw_done_at is None:
            return False
        local = now.astimezone(LONDON)
        since = local.replace(hour=7, minute=0, second=0, microsecond=0)
        if local < since:
            since -= timedelta(days=1)
        return self.dhw_done_at >= since

    @staticmethod
    def trial_day_is_baseline(now: datetime) -> bool:
        """In trial mode, even days (by ordinal, local date) run the ordinary thermostat."""
        from ..timeutils import LONDON

        return now.astimezone(LONDON).date().toordinal() % 2 == 0

    # ------------------------------------------------------------------ guards
    def configured(self) -> tuple[bool, str]:
        if not self.settings.control_enabled:
            return False, "control is not enabled"
        if self.settings.operating_mode not in (OperatingMode.BALANCED, OperatingMode.MAX_SAVINGS):
            return False, f"operating mode is {self.settings.operating_mode.value}; control needs balanced or max_savings"
        if not self.settings.control_climate_entity:
            return False, "no climate entity configured"
        return True, "configured"

    def last_choice(self, own_curve: float | None) -> tuple[str, float | None] | None:
        """(mode, curve) in force since the last cycle, in the planner's terms."""
        last = self.history[-1] if self.history else None
        if last is None or last.mode not in ("boost", "coast", "ease", "hold"):
            return None
        return last.mode, None if own_curve is None else (self.curve["commanded"] if self.curve else own_curve)

    def offset_for(self, mode: str) -> float:
        scale = 1.0 if self.settings.operating_mode == OperatingMode.BALANCED else 1.5
        off = MODE_OFFSET.get(mode, 0.0) * min(self.settings.control_max_offset_c * scale, 2.0)
        return round(off * 2) / 2  # half-degree steps, what controllers accept

    # ------------------------------------------------------------------ main cycle
    async def step(self, s, now: datetime, plan: dict[str, Any], indoor_c: float | None, indoor_age: timedelta | None,
                   model_confidence: float | None) -> ControlDecision:
        """One cycle: the room target, then the heating curve. The curve follows the plan only in a cycle where
        every guard passed; in any other it goes back to the home's own."""
        self._curve_wanted = None
        d = await self._step(s, now, plan, indoor_c, indoor_age, model_confidence)
        try:
            if self._curve_wanted is not None and self.settings.control_curve:
                await self._curve_step(s, now, *self._curve_wanted)
            else:
                await self._curve_release(s, now, d.reason if self.settings.control_curve else "changing the heating curve is switched off")
        except Exception as exc:  # noqa: BLE001
            self._log_curve(s, now, "failed", f"heating curve: {exc}")
        self._save()
        return d

    async def _step(self, s, now: datetime, plan: dict[str, Any], indoor_c: float | None, indoor_age: timedelta | None,
                    model_confidence: float | None) -> ControlDecision:
        ok, why = self.configured()
        if not ok:
            return await self._release_if_holding(s, now, f"blocked: {why}", "off")
        entity = self.settings.control_climate_entity
        try:
            live, _info = await self.adapter.current_target(entity)
        except Exception as exc:  # noqa: BLE001
            return self._log(s, now, ControlDecision(False, "failed", f"could not read {entity}: {exc}"), entity)
        current = self._seen(entity, live, now)
        if self.holding and current is not None and self.last_change_at is None and self.baseline_setpoint_c is not None and \
                self.last_commanded_c is not None and abs(current - self.baseline_setpoint_c) < 0.05:
            self.holding, self.last_commanded_c = False, None  # after a restart: the change saved on disk never reached the thermostat
        # manual override: the target is not what we last set
        if self.holding and self.last_commanded_c is not None and current is not None and abs(current - self.last_commanded_c) > 0.05:
            self.override_until = now + timedelta(hours=self.settings.control_override_hours)
            self.holding = False
            if self.baseline_setpoint_c is not None and abs(current - self.baseline_setpoint_c) < 0.05:
                # back at the home's own target, or our change never showed: send it once more, in case ours is still on its way
                try:
                    await self._send(entity, self.baseline_setpoint_c, [self.last_commanded_c], now)
                except Exception as exc:  # noqa: BLE001
                    log.warning("could not confirm the target on %s: %s", entity, exc)
            self.baseline_setpoint_c = current
            self.last_commanded_c = None
            return self._log(s, now, ControlDecision(False, "released", f"manual change detected (target {current} °C); backing off for {self.settings.control_override_hours:g} h", previous_c=current, waiting_for="override"), entity)
        if self.override_until and now < self.override_until:
            return self._log(s, now, ControlDecision(False, "blocked", f"manual override in force until {self.override_until.isoformat(timespec='minutes')}", waiting_for="override"), entity, quiet=True)
        if self.settings.trial_mode and self.trial_day_is_baseline(now):
            d = await self._release_if_holding(s, now, "trial: baseline day, ordinary thermostat in charge", "trial")
            await self._dhw_release(s, now, "trial: baseline day")
            return d
        # Reheating the cylinder in the cheapest hours needs prices, not a model of the house.
        try:
            await self._dhw_step(s, now, plan)
        except Exception as exc:  # noqa: BLE001
            self._log(s, now, ControlDecision(False, "failed", f"hot water: {exc}"), self.settings.control_dhw_entity)
        unsure = model_confidence is None or model_confidence < 0.5
        if plan.get("status") != "model_based":
            return await self._release_if_holding(s, now, "blocked: plan is not model-based yet", "learning" if unsure else "plan")
        if unsure:
            return await self._release_if_holding(s, now, f"blocked: building model confidence {0 if model_confidence is None else model_confidence:.0%} is below 50%", "learning")
        if indoor_c is None or indoor_age is None or indoor_age > timedelta(minutes=30):
            return await self._release_if_holding(s, now, "blocked: indoor temperature reading is missing or stale", "reading")
        if plan.get("storage_learned") is False:
            return await self._release_if_holding(s, now, "blocked: how well the house holds heat has not been learned yet, so pre-heating could miss", "learning")
        if not self.holding:
            self.baseline_setpoint_c = current
        base = self.baseline_setpoint_c if self.baseline_setpoint_c is not None else (plan.get("model") or {}).get("setpoint_c", 21.0)
        tol = float((plan.get("model") or {}).get("tolerance_c", 1.0))
        mode = self._current_mode(plan, now)
        if indoor_c < base - tol - 0.5 and mode in ("coast", "ease"):  # extra heat is welcome in a cool house, less is not
            return await self._release_if_holding(s, now, f"blocked: indoor {indoor_c:.1f} °C is below the comfort band; leaving the thermostat alone", "cold")
        curve_plan, curve_now = plan.get("curve"), self._planned_curve(plan, now)
        if curve_plan and curve_now is not None:
            self._curve_wanted = (curve_plan, curve_now)
        target = round((base + self.offset_for(mode)) * 2) / 2
        if self._curve_wanted is not None and self.settings.control_curve and mode == "boost" and indoor_c < base - 0.5:
            target = base  # the room is still short of its target, so hotter water is enough on its own
        if current is not None and abs(current - target) < 0.05:
            self.holding = self.holding or target != base
            return self._log(s, now, ControlDecision(False, "holding" if self.holding else "idle", f"target already {target} °C ({mode})", target_c=target, mode=mode), entity, quiet=True)
        if self.last_change_at and now - self.last_change_at < timedelta(minutes=25):
            return self._log(s, now, ControlDecision(False, "holding" if self.holding else "idle", "changed less than 25 minutes ago; waiting", target_c=target, mode=mode), entity, quiet=True)
        before = (self.holding, self.last_commanded_c)
        self.holding, self.last_commanded_c = target != base, target
        self._save()
        try:
            await self._send(entity, target, [live, current], now)
        except Exception as exc:  # noqa: BLE001
            self.holding, self.last_commanded_c = before
            return self._log(s, now, ControlDecision(False, "failed", f"write to {entity} failed: {exc}", target_c=target, previous_c=current, mode=mode), entity)
        self.last_change_at = now
        return self._log(s, now, ControlDecision(True, "holding" if self.holding else "idle", f"set {entity} to {target} °C for '{mode}' (occupant setpoint {base} °C)", target_c=target, previous_c=current, mode=mode), entity)

    async def release(self, s, now: datetime, reason: str = "released") -> ControlDecision:
        await self._dhw_release(s, now, reason)
        d = await self._release_if_holding(s, now, reason)
        try:
            await self._curve_release(s, now, reason)
        except Exception as exc:  # noqa: BLE001
            self._log_curve(s, now, "failed", f"{reason}; putting the heating curve back failed, will try again: {exc}")
        self._save()
        return d

    # ------------------------------------------------------------------ heating curve
    def own_curve(self, entity: str, live: float | None, now: datetime) -> float | None:
        """The home's own curve, whatever the entity shows while Heat Pump Pilot has changed it or has just put it back."""
        if self.curve and self.curve["entity"] == entity:
            return self.curve["own"]
        r = self.curve_restored
        if r and r["entity"] == entity and now - datetime.fromisoformat(r["at"]) < CURVE_SETTLE:
            return r["own"]
        return live

    def forget_curve(self) -> None:
        """A person has just set the curve themselves: theirs is now the home's own."""
        self.curve = self.curve_restored = None
        self._save()

    async def _curve_step(self, s, now: datetime, info: dict[str, Any], wanted: float) -> None:
        entity = info["entity_id"]
        if self.curve and self.curve["entity"] != entity:
            await self._curve_release(s, now, "the heating curve setting has a different name now")
            return
        live = await self.adapter.current_state(entity)
        if live is None:
            return
        since = now - datetime.fromisoformat(self.curve["at"]) if self.curve else None
        if self.curve and abs(live - self.curve["commanded"]) > 0.011:
            known = any(abs(live - self.curve[k]) < 0.011 for k in ("previous", "own"))
            if known and since < CURVE_SETTLE:
                return  # not shown in Home Assistant yet
            if not known:
                await self._curve_changed_by_hand(s, now, live)
                return
        own = self.own_curve(entity, live, now)
        if abs(own - float(info["own"])) > 0.011:
            return  # the plan was made for another curve; the next one will not be
        if not self.curve and abs(live - own) > 0.011:
            return  # just put back, and not shown yet
        lo, hi = curve_limits(own, info.get("min"), info.get("max"))
        step = float(info.get("step") or 0.05)
        target = own if abs(wanted - own) < 0.011 else round(min(hi, max(lo, own + round((wanted - own) / step) * step)), 4)
        if abs(live - target) < 0.011 and (target != own or not self.curve):
            return
        if since is not None and since < MIN_BETWEEN_CHANGES:
            return
        if self.curve_restored and not self.curve and now - datetime.fromisoformat(self.curve_restored["at"]) < MIN_BETWEEN_CHANGES:
            return
        if target == own:
            await self._curve_release(s, now, "back to normal running")
            return
        before = self.curve
        self.curve = {"entity": entity, "own": own, "commanded": target, "previous": live, "at": now.isoformat()}
        self._save()  # before the change, so the home's own value is never only in memory
        try:
            await self.adapter.set_number(entity, target)
        except Exception as exc:  # noqa: BLE001
            # it may have arrived all the same, so the record stays and the curve is put back when this ends
            self.curve = {**self.curve, "commanded": (before or {}).get("commanded", own), "previous": target}
            self._log_curve(s, now, "failed", f"could not set the heating curve to {target:g}: {exc}", entity=entity)
            return
        self._log_curve(s, now, "executed", f"heating curve {'raised' if target > own else 'lowered'} to {target:g} (your own is {own:g})", "set", entity, target, live)

    async def _curve_changed_by_hand(self, s, now: datetime, live: float) -> None:
        entity = self.curve["entity"]
        self.curve = self.curve_restored = None
        await self._release_if_holding(s, now, "the heating curve was changed by hand", "override")
        self.override_until = now + timedelta(hours=self.settings.control_override_hours)
        self._log_curve(s, now, "released", f"heating curve changed by hand to {live:g}; that is now your own, and the heating is left alone for {self.settings.control_override_hours:g} h", "end", entity)

    async def _curve_release(self, s, now: datetime, reason: str) -> None:
        if not self.curve:
            return
        c = self.curve
        live = await self.adapter.current_state(c["entity"])
        if live is not None and not any(abs(live - c[k]) < 0.011 for k in ("commanded", "previous", "own")):
            await self._curve_changed_by_hand(s, now, live)
            return
        await self.adapter.set_number(c["entity"], c["own"])  # an error leaves the record, so the next cycle tries again
        self.curve, self.curve_restored = None, {"entity": c["entity"], "own": c["own"], "at": now.isoformat()}
        self._log_curve(s, now, "executed", f"heating curve put back to your own {c['own']:g}: {reason}", "end", c["entity"], c["own"], live)

    @staticmethod
    def _planned_curve(plan: dict[str, Any], now: datetime) -> float | None:
        for p in plan.get("predicted", []):
            start = datetime.fromisoformat(p["start"])
            if start <= now < start + timedelta(minutes=30):
                return p.get("curve")
        return None

    def _log_curve(self, s, now: datetime, status: str, reason: str, kind: str = "note", entity: str | None = None,
                   value: float | None = None, previous: float | None = None) -> None:
        s.add(m.ControlExecutionLog(property_id=self.property_id, ts=now, action=f"curve.auto.{kind}", target=entity,
                                    requested_value=None if value is None else str(value), previous_value=None if previous is None else str(previous),
                                    status=status, reason=reason))
        log.info("control: %s (%s)", reason, status)

    # ------------------------------------------------------------------ hot water
    def _dhw_action_now(self, plan: dict[str, Any], now: datetime) -> bool:
        for a in plan.get("actions", []):
            if a.get("kind") == "heat_hot_water" and datetime.fromisoformat(a["start"]) <= now < datetime.fromisoformat(a["end"]):
                return True
        return False

    async def _dhw_step(self, s, now: datetime, plan: dict[str, Any]) -> None:
        entity = self.settings.control_dhw_entity
        if not entity:
            return
        wanted = self._dhw_action_now(plan, now)
        live, _ = await self.adapter.current_target(entity)
        current = self._seen(entity, live, now)
        if self.dhw_holding and self.dhw_baseline_c is not None and current is not None and self.dhw_last_change_at and \
                abs(current - (self.dhw_baseline_c + self.settings.control_dhw_boost_c)) > 0.05:
            self.dhw_holding = False  # someone changed it; leave it alone
            self.dhw_baseline_c = None
            self._log(s, now, ControlDecision(False, "released", f"hot water target changed by hand to {current} °C; leaving it"), entity)
            return
        if wanted and not self.dhw_holding:
            if current is None:
                return
            if self.dhw_last_change_at and now - self.dhw_last_change_at < timedelta(minutes=25):
                return
            target = round(current + self.settings.control_dhw_boost_c, 1)
            await self._send(entity, target, [live, current], now)
            self.dhw_baseline_c, self.dhw_holding, self.dhw_last_change_at = current, True, now
            self.dhw_started_at = now
            self._save()
            self._log(s, now, ControlDecision(True, "holding", f"raised hot water target on {entity} to {target} °C for the planned reheat (was {current} °C)", target_c=target, previous_c=current, mode="heat_hot_water"), entity)
        elif not wanted and self.dhw_holding:
            if self.dhw_started_at is None or now - self.dhw_started_at >= timedelta(minutes=25):
                self.dhw_done_at = self.dhw_started_at or now  # by its start: one that ends just after 07:00 belongs to the night before
            await self._dhw_release(s, now, "planned reheat finished")

    async def _dhw_release(self, s, now: datetime, reason: str) -> None:
        entity = self.settings.control_dhw_entity
        if not (self.dhw_holding and entity and self.dhw_baseline_c is not None):
            return
        try:
            await self._send(entity, self.dhw_baseline_c, [self.dhw_baseline_c + self.settings.control_dhw_boost_c], now)
            self._log(s, now, ControlDecision(True, "released", f"{reason}; hot water target restored to {self.dhw_baseline_c} °C", target_c=self.dhw_baseline_c), entity)
        except Exception as exc:  # noqa: BLE001
            self._log(s, now, ControlDecision(False, "failed", f"{reason}; restoring hot water target failed, will try again: {exc}"), entity)
            return  # still holding, so the next cycle tries again
        self.dhw_holding, self.dhw_baseline_c, self.dhw_last_change_at = False, None, now
        self._save()

    # ------------------------------------------------------------------ helpers
    async def _release_if_holding(self, s, now: datetime, reason: str, waiting_for: str | None = None) -> ControlDecision:
        entity = self.settings.control_climate_entity
        if not self.holding or self.baseline_setpoint_c is None or not entity:
            return self._log(s, now, ControlDecision(False, "blocked" if reason.startswith("blocked") else "idle", reason, waiting_for=waiting_for), entity, quiet=True)
        try:
            await self._send(entity, self.baseline_setpoint_c, [self.last_commanded_c], now)
            d = ControlDecision(True, "released", f"{reason}; restored occupant setpoint {self.baseline_setpoint_c} °C", target_c=self.baseline_setpoint_c, previous_c=self.last_commanded_c)
        except Exception as exc:  # noqa: BLE001
            d = ControlDecision(False, "failed", f"{reason}; restoring {self.baseline_setpoint_c} °C failed, will try again: {exc}", target_c=self.baseline_setpoint_c, waiting_for=waiting_for)
            return self._log(s, now, d, entity)  # still holding, so the next cycle tries again
        d.waiting_for = waiting_for
        self.holding = False
        self.last_commanded_c = None
        self.last_change_at = now
        return self._log(s, now, d, entity)

    @staticmethod
    def _current_mode(plan: dict[str, Any], now: datetime) -> str:
        for p in plan.get("predicted", []):
            start = datetime.fromisoformat(p["start"])
            if start <= now < start + timedelta(minutes=30):
                return p.get("mode", "hold")
        return "hold"

    def _log(self, s, now: datetime, d: ControlDecision, entity: str | None, quiet: bool = False) -> ControlDecision:
        self.history.append(d)
        self.history = self.history[-50:]
        if not quiet or d.acted:
            s.add(m.ControlExecutionLog(property_id=self.property_id, ts=now, action="climate.set_temperature" if d.target_c is not None else "none",
                                        target=entity, requested_value=None if d.target_c is None else str(d.target_c),
                                        previous_value=None if d.previous_c is None else str(d.previous_c),
                                        status="executed" if d.acted else d.status, reason=d.reason))
            log.info("control: %s (%s)", d.reason, d.status)
        return d

    def heating_now(self) -> str:
        """Who is running the heating at this moment, and if not Heat Pump Pilot, what it is waiting for."""
        if not self.configured()[0]:
            return "off"
        if self.holding or self.curve:
            return "controlling"
        last = self.history[-1] if self.history else None
        if last is None or last.waiting_for == "off":  # switched on since the last cycle
            return "first_check"
        return last.waiting_for or ("failed" if last.status == "failed" else "controlling")

    def status(self) -> dict[str, Any]:
        ok, why = self.configured()
        last = self.history[-1] if self.history else None
        return {"configured": ok, "heating": self.heating_now(), "reason": why, "entity": self.settings.control_climate_entity, "holding": self.holding,
                "occupant_setpoint_c": self.baseline_setpoint_c, "commanded_c": self.last_commanded_c,
                "override_until": self.override_until.isoformat() if self.override_until else None,
                "last": {"status": last.status, "reason": last.reason, "target_c": last.target_c, "mode": last.mode} if last else None,
                "max_offset_c": self.settings.control_max_offset_c, "mode": self.settings.operating_mode.value,
                "hot_water": {"entity": self.settings.control_dhw_entity, "holding": self.dhw_holding, "baseline_c": self.dhw_baseline_c},
                "trial_mode": self.settings.trial_mode,
                "curve": {"allowed": self.settings.control_curve, "changed": self.curve is not None,
                          "own": self.curve["own"] if self.curve else None, "now": self.curve["commanded"] if self.curve else None}}
