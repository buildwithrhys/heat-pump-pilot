"""What gas would cost, from the prices Octopus publishes for each region and day.

No account or key is needed, so this works for every supplier's customers. Flexible Octopus follows
Ofgem's price cap, the price most homes on a default tariff pay, which makes it the sensible default.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from ..timeutils import LONDON, local_day_bounds

# choice -> (name shown, product code prefix, whether it is a fixed deal)
GAS_TARIFFS: dict[str, tuple[str, str, bool]] = {
    "flexible": ("Flexible Octopus", "VAR-", False),
    "tracker": ("Octopus Tracker", "SILVER-", False),
    "fixed": ("Octopus 12M Fixed", "OE-FIX-12M-", True),
}

# Used only until the first prices arrive, or if Octopus cannot be reached: Ofgem's average price cap rates
# for direct debit, including VAT. (first day, pence per kWh, pence per day)
CAP_FALLBACK: list[tuple[date, float, float]] = [(date(2026, 10, 1), 7.97, 29.68), (date(2027, 1, 1), 10.96, 29.65)]

# One town near the middle of each electricity region, to guess the region when no Octopus tariff names it.
_REGION_CENTRES = {"A": (52.4, 0.9), "B": (52.9, -1.1), "C": (51.5, -0.1), "D": (53.1, -3.0), "E": (52.5, -2.0), "F": (54.8, -1.6), "G": (53.7, -2.5),
                   "P": (57.5, -4.2), "N": (55.8, -4.1), "J": (51.2, 0.4), "H": (51.1, -1.4), "K": (51.7, -3.6), "L": (50.8, -3.8), "M": (53.7, -1.2)}


def nearest_region(lat: float | None, lon: float | None) -> str | None:
    if lat is None or lon is None or not (49.5 < lat < 61 and -9 < lon < 2.5):
        return None
    return min(_REGION_CENTRES, key=lambda r: math.hypot(lat - _REGION_CENTRES[r][0], (lon - _REGION_CENTRES[r][1]) * 0.62))


@dataclass(frozen=True)
class GasDay:
    unit_p_per_kwh: float
    standing_p_per_day: float | None
    published: bool  # a published price for that day, rather than a stand-in


def cap_price(d: date) -> tuple[float, float]:
    past = [x for x in CAP_FALLBACK if x[0] <= d] or CAP_FALLBACK[:1]
    return past[-1][1], past[-1][2]


def value_on(rows: list[dict[str, Any]], d: date, fixed: bool) -> float | None:
    """The price in force at midday on *d* for someone paying by direct debit. A fixed deal keeps one price, so
    days before it went on sale use the price it is sold at."""
    noon = local_day_bounds(d)[0] + timedelta(hours=12)
    mine = []
    for r in rows:
        if r.get("payment_method") not in (None, "", "DIRECT_DEBIT") or r.get("value_inc_vat") is None:
            continue
        begins = datetime.fromisoformat(r["valid_from"].replace("Z", "+00:00")) if r.get("valid_from") else None
        ends = datetime.fromisoformat(r["valid_to"].replace("Z", "+00:00")) if r.get("valid_to") else None
        mine.append((begins, ends, float(r["value_inc_vat"])))
    for begins, ends, v in mine:
        if (begins is None or begins <= noon) and (ends is None or noon < ends):
            return v
    if fixed and mine:
        return min(mine, key=lambda x: (x[0] is not None, x[0] or noon))[2]
    return None


def today_local(now: datetime) -> date:
    return now.astimezone(LONDON).date()
