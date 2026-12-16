"""Today's date in a roadmap's time zone.

States, scheduled dates and recurring windows depend on the calendar date, so every roadmap names its zone
(`timezone` in registry.json, an IANA name); without one the machine's local zone applies.
`ROADMAP_TODAY=YYYY-MM-DD` overrides the date, for tests and for reviewing a past or future day.
The `tzdata` package supplies zone data on Windows; without it the common US zones still work from the US
daylight-saving rule, and any other zone is refused rather than guessed.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone

# Standard and daylight UTC offsets, in hours, for the zones computed without a zone database.
US_ZONES = {
    "America/New_York": (-5, -4), "America/Chicago": (-6, -5), "America/Denver": (-7, -6),
    "America/Phoenix": (-7, -7), "America/Los_Angeles": (-8, -7), "America/Anchorage": (-9, -8),
    "Pacific/Honolulu": (-10, -10),
}


class UnknownZone(ValueError):
    """A time zone name that neither the zone database nor the built-in US rules know."""


def _nth_sunday(year: int, month: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


def _us_offset(now: datetime, std: int, dst: int) -> int:
    """The UTC offset at `now`: daylight time from 2:00 standard time on the second Sunday of March to
    2:00 daylight time on the first Sunday of November."""
    if std == dst:
        return std
    starts = datetime.combine(_nth_sunday(now.year, 3, 2), datetime.min.time(), timezone.utc) + timedelta(hours=2 - std)
    ends = datetime.combine(_nth_sunday(now.year, 11, 1), datetime.min.time(), timezone.utc) + timedelta(hours=2 - dst)
    return dst if starts <= now < ends else std


def _zone(name: str):
    try:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    except ImportError:  # pragma: no cover - Python without zoneinfo
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def known(name: str) -> bool:
    return name == "UTC" or name in US_ZONES or _zone(name) is not None


def today(zone_name: str | None, now: datetime | None = None) -> date:
    """The calendar date in `zone_name` (an IANA name), or in the machine's zone when it is None."""
    override = os.environ.get("ROADMAP_TODAY")
    if override:
        return date.fromisoformat(override)
    now = now or datetime.now(timezone.utc)
    if not zone_name:
        return now.astimezone().date()
    if zone_name == "UTC":
        return now.astimezone(timezone.utc).date()
    zone = _zone(zone_name)
    if zone is not None:
        return now.astimezone(zone).date()
    if zone_name in US_ZONES:
        return (now.astimezone(timezone.utc) + timedelta(hours=_us_offset(now, *US_ZONES[zone_name]))).date()
    raise UnknownZone(f"unknown time zone {zone_name!r}: use an IANA name such as Europe/London "
                      f"(zone data comes from the tzdata package)")
