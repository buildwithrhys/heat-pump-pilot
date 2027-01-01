"""Electricity prices typed in by the person, for suppliers Heat Pump Pilot cannot read.

The Octopus integration publishes half-hourly rates; most suppliers' integrations do not. A short
schedule covers them: ``00:00 7.9, 05:00 26.5`` means 7.9p from midnight and 26.5p from 05:00, every
day, in UK clock time. A single number is one price all day.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..domain import Provenance, RateInterval, StandingCharge, TariffSnapshot
from ..timeutils import LONDON, half_hour_slots

MANUAL_CODE = "MANUAL"
MAX_PENCE = 200.0
_ENTRY = re.compile(r"^(\d{1,2}):(\d{2})\s*(?:=|-)?\s*(\d+(?:\.\d+)?)\s*p?$")
_HOW = "Write each price change as a start time and a price in pence, for example 00:00 7.9, 05:00 26.5"


def parse_schedule(text: str) -> list[tuple[int, float]]:
    """``[(minute of the day, pence per kWh), ...]`` in time order. Raises ValueError with a plain message."""
    parts = [p.strip() for p in re.split(r"[,;\n]", text or "") if p.strip()]
    if not parts:
        raise ValueError(_HOW)
    if len(parts) == 1 and re.fullmatch(r"\d+(?:\.\d+)?\s*p?", parts[0]):
        out = [(0, float(parts[0].rstrip("p ")))]
    else:
        out = []
        for p in parts:
            m = _ENTRY.match(p)
            if not m:
                raise ValueError(f"'{p}' is not a time and a price. {_HOW}")
            hh, mm = int(m[1]), int(m[2])
            if hh > 23 or mm not in (0, 30):
                raise ValueError(f"'{p}': times must be on the hour or half hour, from 00:00 to 23:30")
            out.append((hh * 60 + mm, float(m[3])))
        if len({t for t, _ in out}) != len(out):
            raise ValueError("Each start time can appear only once")
    if any(price > MAX_PENCE for _, price in out):
        raise ValueError(f"Prices are in pence per kWh and must be {MAX_PENCE:g}p or less")
    return sorted(out)


def price_at(schedule: list[tuple[int, float]], when: datetime) -> float:
    """The price in force at *when*. Before the first start time, the last price of the day still applies."""
    local = when.astimezone(LONDON)
    minute = local.hour * 60 + local.minute
    current = schedule[-1][1]
    for start, price in schedule:
        if start <= minute:
            current = price
    return current


def local_midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), tzinfo=LONDON).astimezone(timezone.utc)


def manual_rates(schedule: list[tuple[int, float]], start: datetime, end: datetime) -> list[RateInterval]:
    """Half-hourly, so a later change of start times replaces the same rows instead of overlapping them."""
    return [RateInterval(start=s, end=e, rate_p_per_kwh=price_at(schedule, s), tariff_code=MANUAL_CODE, provenance=Provenance.USER)
            for s, e in half_hour_slots(start, end)]


class TariffSource:
    """The prices typed on the Settings tab when there are any, otherwise the supplier's integration."""

    DAYS_AHEAD = 3

    def __init__(self, inner: Any, settings: Any, clock: Any):
        self.inner = inner
        self.settings = settings
        self.clock = clock

    def __getattr__(self, name: str) -> Any:  # metered_intervals and anything else the supplier's provider offers
        if name == "inner":
            raise AttributeError(name)
        return getattr(self.inner, name)

    @property
    def manual(self) -> bool:
        return bool(self.settings.manual_rates)

    @property
    def name(self) -> str:
        return "prices_from_settings" if self.manual else self.inner.name

    async def snapshot(self) -> TariffSnapshot:
        if not self.manual:
            return await self.inner.snapshot()
        now = self.clock.now()
        today = now.astimezone(LONDON).date()
        start = local_midnight(today)
        rates = manual_rates(parse_schedule(self.settings.manual_rates), start, local_midnight(today + timedelta(days=self.DAYS_AHEAD)))
        sc = self.settings.manual_standing_charge_p_per_day
        charges = [StandingCharge(start=start, end=None, pence_per_day=sc, tariff_code=MANUAL_CODE)] if sc is not None else []
        return TariffSnapshot(observed_at=now, import_tariff_code=MANUAL_CODE, rates=rates, standing_charges=charges)

    async def rate_history(self, start: datetime, end: datetime) -> list[RateInterval]:
        # past prices are filled by Platform.fill_manual_history, which never re-prices a day already priced
        return [] if self.manual else await self.inner.rate_history(start, end)

    async def health(self) -> Any:
        if not self.manual:
            return await self.inner.health()
        from ..integrations.base import ProviderHealth

        return ProviderHealth(self.name, True, self.clock.now(), None, details={"prices": self.settings.manual_rates})
