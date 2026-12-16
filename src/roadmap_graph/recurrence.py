"""Recurring items: the cadence, the window that opens before each due date, and the next due date.

A recurring item never finishes. `every` is its cadence (`1w`, `2w`, `1m`, `3m`, `1y`, `10d`), `due` the date its
next occurrence is due, and `lead` (optional, `3d` or `1w`) how long before that date the occurrence opens; until
then it is scheduled. Completing an occurrence moves `due` forward by whole periods until it is past both the old
due date and the completion date, so missed occurrences never pile up.

Months step by calendar month: a due date on the last day of its month stays on the last day of each month
(Jan 31, Feb 28, Mar 31); any other day keeps its day of month, or the month's last day when the month is shorter.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

CADENCE_RE = re.compile(r"^([1-9]\d{0,2})([dwmy])$")
LEAD_RE = re.compile(r"^(0|[1-9]\d{0,2})([dw])$")
UNITS = {"d": ("day", "days"), "w": ("week", "weeks"), "m": ("month", "months"), "y": ("year", "years")}
DEFAULT_LEAD_CAP = 7  # days: an occurrence opens at most a week early unless `lead` says otherwise


def parse(every) -> tuple[int, str] | None:
    """`2w` -> (2, "w"); None when it is not a cadence."""
    match = CADENCE_RE.match(every) if isinstance(every, str) else None
    return (int(match.group(1)), match.group(2)) if match else None


def parse_lead(lead) -> int | None:
    """`3d` -> 3, `1w` -> 7; None when it is not a lead."""
    match = LEAD_RE.match(lead) if isinstance(lead, str) else None
    if not match:
        return None
    return int(match.group(1)) * (7 if match.group(2) == "w" else 1)


def shortest_period(every: str) -> int:
    """The fewest days one period can span: a month is at least 28 days, a year 365."""
    n, unit = parse(every) or (1, "d")
    return n * {"d": 1, "w": 7, "m": 28, "y": 365}[unit]


def default_lead(every: str) -> int:
    """Half the period, at most a week: a weekly item opens 3 days early, a monthly one 7, a daily one on the day."""
    return min(DEFAULT_LEAD_CAP, shortest_period(every) // 2)


def lead_days(node: dict) -> int:
    explicit = parse_lead(node.get("lead"))
    return explicit if explicit is not None else default_lead(node.get("every", "1d"))


def describe(every) -> str:
    """`1w` -> "every week", `3m` -> "every 3 months"."""
    parsed = parse(every)
    if parsed is None:
        return f"every {every}"
    n, unit = parsed
    one, many = UNITS[unit]
    return f"every {one}" if n == 1 else f"every {n} {many}"


def add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    month_end = day.day == calendar.monthrange(day.year, day.month)[1]
    return date(year, month, last if month_end else min(day.day, last))


def step(day: date, every: str) -> date:
    n, unit = parse(every) or (1, "d")
    if unit == "d":
        return day + timedelta(days=n)
    if unit == "w":
        return day + timedelta(weeks=n)
    return add_months(day, n * (12 if unit == "y" else 1))


def next_due(due: date, every: str, completed: date) -> date:
    """The first date one or more whole periods after `due` that is also after `completed`."""
    nxt = step(due, every)
    while nxt <= completed:
        nxt = step(nxt, every)
    return nxt


def window_opens(node: dict) -> date | None:
    """The date the node's next occurrence opens: its due date less its lead. None without a valid due date."""
    due = node.get("due")
    try:
        day = date.fromisoformat(due) if isinstance(due, str) else None
    except ValueError:
        return None
    return day - timedelta(days=lead_days(node)) if day else None
