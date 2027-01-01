"""What the home's electricity really cost in each hour, once a battery and solar are counted.

Everything running in an hour shares that hour's sources alike: nothing in a house chooses the grid while
something else uses the battery. What left the battery is priced at what it cost to put in; solar is free.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable


@dataclass(frozen=True)
class HourSupply:
    grid_kwh: float  # bought and used in the hour, leaving out what went into the battery
    battery_kwh: float  # taken from the battery for the home
    battery_price: float  # pence per kWh it had cost to buy
    sunny: bool  # the panels were producing, so use beyond the two above was solar


SUNNY_KW = 0.1


def home_supply(imported: dict[datetime, float], charged: dict[datetime, float], discharged: dict[datetime, float], exported: dict[datetime, float],
                pv_kw: dict[datetime, float], price: Callable[[datetime], float | None]) -> dict[datetime, HourSupply]:
    """Hours without a meter reading are left out, so the caller falls back to the grid price."""
    stored, cost = 0.0, 0.0
    last: float | None = None  # what the battery's contents cost per kWh, once known
    out: dict[datetime, HourSupply] = {}
    for h in sorted(set(imported) | set(charged) | set(discharged)):
        ch, dis, imp = charged.get(h, 0.0), discharged.get(h, 0.0), imported.get(h)
        p = price(h)
        if ch > 0 and imp is not None and p is not None:
            stored += ch
            cost += min(ch, imp) * p  # the rest came from the sun
            last = cost / stored
        if dis > 0 and stored > 0:
            kept = max(stored - dis, 0.0)
            cost *= kept / stored
            stored = kept
        if imp is None or h not in discharged or (dis > 0 and last is None):
            continue
        out[h] = HourSupply(max(imp - ch, 0.0), max(dis - exported.get(h, 0.0), 0.0), last or 0.0, pv_kw.get(h, 0.0) >= SUNNY_KW)
    return out


def blended_cost(kwh: float, grid_price: float, hour_kwh: float, supply: HourSupply) -> float:
    """Pence for *kwh* used in an hour when the heat pump used *hour_kwh* in all."""
    known = supply.grid_kwh + supply.battery_kwh
    if known <= 0:
        return 0.0 if supply.sunny else kwh * grid_price
    blend = (supply.grid_kwh * grid_price + supply.battery_kwh * supply.battery_price) / known
    from_known = min(1.0, known / hour_kwh) if supply.sunny and hour_kwh > 0 else 1.0
    return kwh * blend * from_known
