"""Model-based optimiser: a dynamic programme over the next 48 hours.

Given the fitted building model (heat loss UA, capacity C, internal gains), the
heat pump COP model, half-hourly prices and the outdoor forecast, it chooses what
to do in every half hour so that the electricity bill is lowest.

It chooses only between things the controller can really do:
- hold: leave the home's own thermostat and heating curve alone;
- boost: raise the heating curve (when the radiators are learned) and the target;
- ease: lower the heating curve, so the water is cooler and the heat pump more efficient;
- coast: lower the target, so the heating stops while the room is above it.

Hotter water costs efficiency, and every curve setting is charged for that, so a
boost is chosen only when the price difference more than pays for it.

The comparison is the same house left alone. Savings are only ever counted at the
same average room temperature: a price per degree-hour is found that makes the
plan at least as warm on average, so running the house cooler never shows as a
saving. No half hour may be more than MAX_BELOW_C cooler than the house left
alone, and the house ends no colder.

State: indoor temperature, interpolated between grid points. A heavy house moves
by only a few hundredths of a degree in half an hour, which rounding would lose.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

import numpy as np

from ..model.curve import Radiators
from ..timeutils import LONDON
from .shadow import ACTION_LABEL, PlanAction

STEP_H = 0.5
T_GRID_STEP = 0.1
MAX_BELOW_C = 0.5  # never plan to be cooler than the house left alone by more than this
MAX_FLOW_C = 45.0  # never raise the curve to water hotter than this
MIN_SAVING_P = 5.0  # below this over the whole plan, leave the heating alone
DHW_REHEAT_DROP_C = 8.0  # a tank this far below its target after the night's reheat may be heated again
STAY_P = 1.0  # do not change from one setting to another for less than this in all, while the price stays the same
STAY_NOW_P = 0.2
SAME_PRICE_P = 0.5
STORE_AHEAD_SLOTS = 48  # a day
SWITCH_COST_P = 0.05  # a half hour away from normal running has to be worth something
SHORTFALL_PENALTY_P_PER_DEG_H = 200.0  # being below the floor
OVERHEAT_PENALTY_P_PER_DEG_H = 20.0  # drifting above the band (waste)
TERMINAL_PENALTY_P_PER_DEG = 150.0  # ending the horizon cooler than the house left alone
DHW_TANK_KWH_PER_K = 0.2  # about 170 litres
DHW_DAILY_DRAW_KWH = 3.0
DHW_COP_FACTOR = 0.85  # hot water needs a hotter flow than heating


@dataclass
class MPCInputs:
    starts: list[datetime]  # slot starts, half-hourly, ascending
    rate_p: list[float]
    t_out: list[float]
    ua_w_per_k: float
    capacity_kwh_per_k: float
    internal_gain_kw: float
    cop_fn: Callable[[float], float]
    hp_capacity_kw: float
    t_in0: float
    setpoint_c: float
    tolerance_c: float = 1.0
    dhw_tank_c: float | None = None
    dhw_setpoint_c: float | None = None
    solar_gain_kw: list[float] = field(default_factory=list)  # optional per-slot gains
    offset_c: float = 1.0  # how far the controller may move the target
    radiators: Radiators | None = None  # None until learned, or when the curve may not be changed
    base_curve: float | None = None  # the home's own curve
    curves: list[float] = field(default_factory=list)  # settings the controller may choose, own curve left out
    max_output_kw: float | None = None  # most the heat pump can give on a raised curve
    dhw_reheated: bool = False  # the planned reheat before the coming morning has already run
    last_choice: tuple[str, float | None] | None = None  # what is set now, so near-equal plans do not flick between settings
    storage_learned: bool = True  # False when capacity_kwh_per_k is a typical value, not learned from this house


def _hhmm(dt: datetime) -> str:
    return dt.astimezone(LONDON).strftime("%H:%M")


def step_temperature(t_in: float, t_out: float, q_kw: float, inp: MPCInputs, gain_kw: float = 0.0) -> float:
    ua_kw = inp.ua_w_per_k / 1000.0
    return t_in + STEP_H / inp.capacity_kwh_per_k * (q_kw + inp.internal_gain_kw + gain_kw - ua_kw * (t_in - t_out))


def _choices(inp: MPCInputs) -> list[tuple[str, float | None]]:
    """(mode, curve) pairs the controller can carry out. Holding comes first, so it wins a tie."""
    base = inp.base_curve
    if inp.radiators is None or base is None:
        return [("hold", None), ("boost", None), ("coast", None)]
    lower, higher = sorted(c for c in inp.curves if c < base), sorted(c for c in inp.curves if c > base)
    return ([("hold", base), ("boost", base)] + [("boost", c) for c in higher] + [("ease", c) for c in reversed(lower)]
            + [("coast", lower[0] if lower else base)])


def _slot_heat(inp: MPCInputs, k: int, mode: str, curve: float | None, t_in, share: float):
    """Heat (kW) a choice delivers at room temperature ``t_in``: what the water temperature allows, and no more
    than the thermostat asks for. None when the choice is not open in this half hour."""
    t_out = inp.t_out[k]
    gain = inp.internal_gain_kw + (inp.solar_gain_kw[k] if k < len(inp.solar_gain_kw) else 0.0)
    rad = inp.radiators
    if rad is not None and curve is not None and inp.base_curve is not None:
        if curve > inp.base_curve and rad.flow_c(curve, t_out, inp.setpoint_c) > MAX_FLOW_C:
            return None
        avail = np.minimum(rad.output_kw(curve, t_out, inp.setpoint_c, t_in), inp.max_output_kw or inp.hp_capacity_kw)
    else:
        avail = inp.hp_capacity_kw
    target = inp.setpoint_c + {"boost": inp.offset_c, "coast": -inp.offset_c}.get(mode, 0.0)
    need = (target - t_in) * inp.capacity_kwh_per_k / STEP_H - gain + inp.ua_w_per_k / 1000.0 * (t_in - t_out)
    return np.clip(need, 0.0, avail * share)


def _slot_cop(inp: MPCInputs, k: int, curve: float | None) -> float:
    cop = inp.cop_fn(inp.t_out[k])
    if inp.radiators is not None and curve is not None and inp.base_curve is not None and curve != inp.base_curve:
        cop *= inp.radiators.efficiency_ratio(curve, inp.base_curve, inp.t_out[k], inp.setpoint_c)
    return max(1.0, cop)


def _run(inp: MPCInputs, space_share: list[float], pick: Callable[[int, float], tuple[str, float | None]]) -> tuple[list[dict[str, Any]], float]:
    t, cost, slots = inp.t_in0, 0.0, []
    for k, st in enumerate(inp.starts):
        mode, curve = pick(k, t)
        q = float(_slot_heat(inp, k, mode, curve, t, space_share[k]))
        cop = _slot_cop(inp, k, curve)
        gain = inp.solar_gain_kw[k] if k < len(inp.solar_gain_kw) else 0.0
        t = step_temperature(t, inp.t_out[k], q, inp, gain)
        elec = q / cop * STEP_H
        cost += elec * inp.rate_p[k]
        slots.append({"start": st, "end": st + timedelta(minutes=30), "rate_p": inp.rate_p[k], "t_out": inp.t_out[k], "heat_kw": round(q, 2),
                      "elec_kwh": round(elec, 3), "cost_p": round(elec * inp.rate_p[k], 2), "t_in": round(t, 2), "cop": round(cop, 2),
                      "mode": "off" if mode == "hold" and q == 0.0 else mode, "curve": curve, "_t": t})
    return slots, cost


def thermostat_baseline(inp: MPCInputs, space_share: list[float] | None = None) -> tuple[list[float], list[float], float]:
    """The house left alone: its own thermostat at the setpoint, on its own heating curve."""
    base = _choices(inp)[0]
    slots, cost = _run(inp, space_share or [1.0] * len(inp.starts), lambda k, t: base)
    return [s["_t"] for s in slots], [s["heat_kw"] for s in slots], cost


def optimise(inp: MPCInputs, space_share: list[float] | None = None) -> dict[str, Any]:
    """``space_share``: the part of each half hour the heat pump is free for space heating, not making hot water."""
    n = len(inp.starts)
    if n == 0:
        return {"status": "not_available", "reason": "No priced slots to plan over."}
    share = space_share or [1.0] * n
    choices = _choices(inp)
    base_slots, base_cost = _run(inp, share, lambda k, t: choices[0])
    base_t = [s["_t"] for s in base_slots]
    below = min(inp.tolerance_c, MAX_BELOW_C)
    hi = inp.setpoint_c + max(inp.tolerance_c, inp.offset_c)
    grid = np.arange(min(inp.t_in0, min(base_t)) - 2.0, max(inp.t_in0, hi, max(base_t)) + 1.0 + 1e-9, T_GRID_STEP)
    m = len(grid)
    ua_kw = inp.ua_w_per_k / 1000.0

    # everything that does not depend on the price of warmth, worked out once
    table: list[list[tuple[int, Any, Any, Any, Any]]] = []
    for k in range(n):
        gain = inp.internal_gain_kw + (inp.solar_gain_kw[k] if k < len(inp.solar_gain_kw) else 0.0)
        floor = min(base_t[k], inp.setpoint_c) - below
        row = []
        # storing heat only makes sense ahead of a dearer price, so never in the dearest hours themselves
        ahead = inp.rate_p[k + 1:k + 1 + STORE_AHEAD_SLOTS]
        worth_storing = bool(ahead) and max(ahead) > inp.rate_p[k] + SAME_PRICE_P
        for a, (mode, curve) in enumerate(choices):
            if mode == "boost" and not worth_storing:
                continue
            q = _slot_heat(inp, k, mode, curve, grid, share[k])
            if q is None:
                continue
            t_next = grid + STEP_H / inp.capacity_kwh_per_k * (q + gain - ua_kw * (grid - inp.t_out[k]))
            pos = np.clip((t_next - grid[0]) / T_GRID_STEP, 0.0, m - 1.000001)
            i = pos.astype(int)
            cost = (q / _slot_cop(inp, k, curve) * STEP_H * inp.rate_p[k] + (SWITCH_COST_P if a else 0.0)
                    + np.clip(floor - t_next, 0, None) * STEP_H * SHORTFALL_PENALTY_P_PER_DEG_H
                    + np.clip(t_next - hi, 0, None) * STEP_H * OVERHEAT_PENALTY_P_PER_DEG_H)
            row.append((a, cost, t_next, i, pos - i))
        table.append(row)

    def solve(warmth_p: float) -> tuple[list[dict[str, Any]], float]:
        ctg = np.clip(base_t[-1] - grid, 0, None) * TERMINAL_PENALTY_P_PER_DEG
        totals: list[list[tuple[int, Any]]] = [[] for _ in range(n)]
        for k in range(n - 1, -1, -1):
            for a, cost, t_next, i, w in table[k]:
                totals[k].append((a, cost - warmth_p * STEP_H * t_next + ctg[i] * (1 - w) + ctg[i + 1] * w))
            ctg = np.min([v for _, v in totals[k]], axis=0)

        now_set = [choices.index(inp.last_choice) if inp.last_choice in choices else -1]
        lost = [STAY_P - STAY_NOW_P]  # what staying put has cost so far; each new plan starts near the limit, or it would never move

        def pick(k: int, t: float) -> tuple[str, float | None]:
            pos = float(np.clip((t - grid[0]) / T_GRID_STEP, 0.0, m - 1.000001))
            i, w = int(pos), pos - int(pos)
            best, best_v, stay_v = 0, math.inf, math.inf
            for a, v in totals[k]:
                x = float(v[i] * (1 - w) + v[i + 1] * w)
                if a == now_set[0]:
                    stay_v = x
                if x < best_v - 1e-6:
                    best, best_v = a, x
            lost[0] += stay_v - best_v
            if lost[0] > STAY_P or (k and abs(inp.rate_p[k] - inp.rate_p[k - 1]) > SAME_PRICE_P):
                now_set[0], lost[0] = best, 0.0
            return choices[now_set[0]]

        return _run(inp, share, pick)

    def warm_enough(slots: list[dict[str, Any]]) -> bool:
        return sum(s["_t"] for s in slots) / n >= sum(base_t) / n - 0.02

    slots, cost = solve(0.0)
    if not warm_enough(slots):
        # the price of warmth that makes the plan as warm on average as the house left alone
        lo_p, hi_p = 0.0, 4.0 * ua_kw * max(max(inp.rate_p), 1.0)
        found = None
        for _ in range(7):
            mid = (lo_p + hi_p) / 2.0
            trial = solve(mid)
            if warm_enough(trial[0]):
                hi_p, found = mid, trial
            else:
                lo_p = mid
        slots, cost = found if found is not None else (base_slots, base_cost)
    if base_cost - cost < MIN_SAVING_P:
        slots, cost = [dict(s) for s in base_slots], base_cost
    for s, b in zip(slots, base_slots):
        s["t_in_baseline"], s["heat_kw_baseline"], s["cost_p_baseline"] = b["t_in"], b["heat_kw"], b["cost_p"]
    return {"status": "model_based", "slots": slots, "cost_p": round(cost, 1), "baseline_cost_p": round(base_cost, 1),
            "comfort_band": [min(min(base_t), inp.setpoint_c) - below, hi], "below_c": below,
            "mean_c": round(sum(s["_t"] for s in slots) / n, 2), "baseline_mean_c": round(sum(base_t) / n, 2)}


def schedule_hot_water(inp: MPCInputs, now: datetime, elec_by_slot: dict[int, float] | None = None) -> list[PlanAction]:
    """Cheapest slots per kWh of hot water heat before 07:00 local tomorrow (or within the horizon).
    ``elec_by_slot``, when given, is filled with the electricity planned for hot water in each slot."""
    if inp.dhw_setpoint_c is None:
        return []
    tank = inp.dhw_tank_c if inp.dhw_tank_c is not None else inp.dhw_setpoint_c - 10.0
    if inp.dhw_reheated and tank > inp.dhw_setpoint_c - DHW_REHEAT_DROP_C:
        return []  # done for this night; planning it again each half hour would only switch the target up and down
    need_kwh = max(0.0, inp.dhw_setpoint_c - tank) * DHW_TANK_KWH_PER_K + DHW_DAILY_DRAW_KWH
    if need_kwh <= 0.3:
        return []
    local = now.astimezone(LONDON)
    deadline = (local + timedelta(days=1)).replace(hour=7, minute=0, second=0, microsecond=0) if local.hour >= 7 else local.replace(hour=7, minute=0, second=0, microsecond=0)
    candidates = [(inp.rate_p[k] / (inp.cop_fn(inp.t_out[k]) * DHW_COP_FACTOR), k) for k, st in enumerate(inp.starts) if st < deadline]
    if not candidates:
        candidates = [(inp.rate_p[k] / (inp.cop_fn(inp.t_out[k]) * DHW_COP_FACTOR), k) for k in range(len(inp.starts))]
    candidates.sort()
    per_slot_kwh = inp.hp_capacity_kw * STEP_H
    chosen: list[int] = []
    got = 0.0
    for _, k in candidates:
        chosen.append(k)
        heat = min(per_slot_kwh, need_kwh - got)
        if elec_by_slot is not None:
            elec_by_slot[k] = round(heat / (inp.cop_fn(inp.t_out[k]) * DHW_COP_FACTOR), 3)
        got += per_slot_kwh
        if got >= need_kwh:
            break
    chosen.sort()
    actions: list[PlanAction] = []
    run: list[int] = []
    def flush():
        if not run:
            return
        ks = run[:]
        rate = sum(inp.rate_p[k] for k in ks) / len(ks)
        cop = sum(inp.cop_fn(inp.t_out[k]) for k in ks) / len(ks) * DHW_COP_FACTOR
        actions.append(PlanAction("heat_hot_water", inp.starts[ks[0]], inp.starts[ks[-1]] + timedelta(minutes=30), round(rate, 2),
                                  f"Cheapest hot water of the day: {rate:.1f} p/kWh of electricity at a hot-water COP of about {cop:.1f}, "
                                  f"so roughly {rate / cop:.1f} p per kWh of heat. Needs about {need_kwh:.1f} kWh"
                                  + (f" (cylinder {tank:.0f} °C, target {inp.dhw_setpoint_c:.0f} °C)." if inp.dhw_tank_c is not None else "."),
                                  saving_p_per_kwh=None))
    for k in chosen:
        if run and k != run[-1] + 1:
            flush()
            run = []
        run.append(k)
    flush()
    return actions


def build_mpc_plan(inp: MPCInputs, now: datetime, model_notes: list[str] | None = None) -> dict[str, Any]:
    dhw_elec: dict[int, float] = {}
    hot_water = schedule_hot_water(inp, now, dhw_elec) if inp.starts else []
    full = inp.hp_capacity_kw * STEP_H
    share = [max(0.0, 1.0 - dhw_elec.get(k, 0.0) * inp.cop_fn(inp.t_out[k]) * DHW_COP_FACTOR / full) for k in range(len(inp.starts))]
    res = optimise(inp, share)
    horizon_end = inp.starts[-1] + timedelta(minutes=30) if inp.starts else now
    base = {"horizon_start": now.isoformat(), "horizon_end": horizon_end.isoformat()}
    if res["status"] != "model_based":
        return {**base, "status": "not_available", "reason": res["reason"], "actions": [],
                "next_action": {"kind": "none", "reason": res["reason"]}, "assumptions": []}
    slots = res["slots"]
    modes = [s["mode"] for s in slots]
    own = inp.base_curve if inp.radiators is not None else None
    actions: list[PlanAction] = []
    # contiguous runs of boost / coast become explained actions
    i = 0
    while i < len(slots):
        j = i
        while j + 1 < len(slots) and modes[j + 1] == modes[i]:
            j += 1
        mode = modes[i]
        run = slots[i:j + 1]
        if mode in ("boost", "coast", "ease"):
            rate = sum(s["rate_p"] for s in run) / len(run)
            t_out = sum(s["t_out"] for s in run) / len(run)
            # what follows (for the reason)
            nxt = slots[j + 1:j + 7]
            nxt_rate = (sum(s["rate_p"] for s in nxt) / len(nxt)) if nxt else None
            if mode == "boost":
                reason = (f"Warm the house from {run[0]['t_in'] if i == 0 else slots[i-1]['t_in']:.1f} to {run[-1]['t_in']:.1f} °C at {rate:.1f} p/kWh"
                          + (f" before prices rise to about {nxt_rate:.1f} p/kWh." if nxt_rate and nxt_rate > rate + 2 else ".")
                          + f" Outside {t_out:.0f} °C, COP about {run[0]['cop']:.1f}.")
                top = max((s["curve"] for s in run if s["curve"] is not None), default=None)
                if own is not None and top is not None and top > own:
                    reason += f" Heating curve raised from {own:.2f} to {top:.2f} while it lasts."
                kind = "preheat_space"
            elif mode == "ease":
                low = min(s["curve"] for s in run)
                reason = (f"Cooler radiators on stored heat: heating curve lowered from {own:.2f} to {low:.2f} while electricity is {rate:.1f} p/kWh. "
                          f"The room goes from {slots[i-1]['t_in'] if i else inp.t_in0:.1f} to {run[-1]['t_in']:.1f} °C, and the heat pump runs more efficiently.")
                kind = "ease_space"
            else:
                reason = (f"Heat pump off; the house drifts from {slots[i-1]['t_in'] if i else inp.t_in0:.1f} to {run[-1]['t_in']:.1f} °C on stored heat "
                          f"while electricity is {rate:.1f} p/kWh, never more than {res['below_c']:.1f} °C cooler than it would otherwise be.")
                kind = "coast_space"
            boost_saving = round(nxt_rate - rate, 2) if (mode == "boost" and nxt_rate and nxt_rate > rate + 0.5) else None
            actions.append(PlanAction(kind, run[0]["start"], run[-1]["end"], round(rate, 2), reason,
                                      saving_p_per_kwh=boost_saving, saving_basis="vs_dear_period" if boost_saving else None))
        i = j + 1
    actions += hot_water
    actions.sort(key=lambda a: a.start)
    upcoming = next((a for a in actions if a.end > now), None)
    cost, base_cost = res["cost_p"], res["baseline_cost_p"]
    tau_h = inp.capacity_kwh_per_k * 1000.0 / inp.ua_w_per_k if inp.ua_w_per_k else 0.0
    assumptions = [
        f"Based on your learned house (it loses about {inp.ua_w_per_k * 24 / 1000:.1f} kW at -3 °C outside"
        + (f" and holds its heat for about {tau_h:.0f} hours) " if inp.storage_learned else ") ") +
        f"and a heat pump efficiency of about {inp.cop_fn(7.0):.1f} at 7 °C outside.",
        f"Your target is {inp.setpoint_c:.1f} °C. The house is never planned to be more than {res['below_c']:.1f} °C cooler than it would be if left alone, and ends no colder.",
        f"The saving is at the same average room temperature ({res['mean_c']:.1f} °C with the plan, {res['baseline_mean_c']:.1f} °C left alone), so none of it comes from a cooler house.",
        (f"It may raise or lower your heating curve of {own:.2f}, and allows for hotter water making the heat pump less efficient." if own is not None
         else "It changes only the thermostat target for now, not the heating curve."),
    ] + ([] if inp.storage_learned else [
        "How well your house holds heat has not been learned yet, so the plan uses a typical house. The temperatures, times and savings could be well off for yours. "
        "It is learned when the room temperature rises and falls by a degree or so, for example with a lower temperature set overnight."]) + list(model_notes or [])
    predicted = [{"start": s["start"].isoformat(), "t_in": s["t_in"], "t_in_baseline": s["t_in_baseline"], "heat_kw": s["heat_kw"],
                  "heat_kw_baseline": s["heat_kw_baseline"], "rate_p": s["rate_p"], "t_out": s["t_out"], "cost_p": s["cost_p"],
                  "cost_p_baseline": s["cost_p_baseline"], "elec_kwh": s["elec_kwh"], "dhw_elec_kwh": dhw_elec.get(k, 0.0), "mode": modes[k], "curve": s["curve"], "cop": s["cop"]}
                 for k, s in enumerate(slots)]
    hours = len(slots) * STEP_H
    return {**base, "status": "model_based",
            "storage_learned": inp.storage_learned,
            "reason": ("" if inp.storage_learned else "Rough estimate, because how well your house holds heat has not been learned yet. ")
                      + f"With this plan, space heating costs about £{cost / 100:.2f} over the next {hours:.0f} hours against £{base_cost / 100:.2f} if the heating is left alone.",
            "horizon_hours": hours,
            "actions": [a.as_dict() for a in actions],
            "next_action": _next(upcoming, now) if upcoming else {"kind": "none", "reason": "Steady heating is the cheapest way to run for now, so nothing is changed."},
            "assumptions": assumptions, "predicted": predicted,
            "cost": {"optimised_p": cost, "baseline_p": base_cost, "saving_p": round(base_cost - cost, 1)}}


def _next(a: PlanAction, now: datetime) -> dict[str, Any]:
    state = "now" if a.start <= now < a.end else "upcoming"
    return {"kind": a.kind, "label": ACTION_LABEL[a.kind], "start": a.start.isoformat(), "end": a.end.isoformat(),
            "rate_p": a.rate_p, "reason": a.reason, "state": state}
