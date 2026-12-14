"""Pure scheduling logic: which snapshot a night gets, and when.

Nothing here imports Home Assistant, so it can be unit tested on its own.
A "night" is named by the date the lights come on; an off time after
midnight still belongs to the night before.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any, Iterable

from .const import (
    DEFAULT_PRIORITY,
    RULE_DAYS_AFTER,
    RULE_DAYS_BEFORE,
    RULE_ID,
    RULE_MATCH,
    RULE_OFF_TIME,
    RULE_ON_TIME,
    RULE_PRIORITY,
    RULE_SNAPSHOT,
)

_TIME_RE = re.compile(
    r"^\s*(?:(?P<h>\d{1,2}):(?P<m>\d{2})"
    r"|(?P<sun>sunrise|sunset)\s*(?:(?P<sign>[+-])\s*(?P<off>\d{1,3}))?)\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TimeSpec:
    """A clock time ("23:00") or a sun event with an offset ("sunset-15")."""

    clock: time | None = None
    sun_event: str | None = None  # "sunrise" or "sunset"
    offset_minutes: int = 0

    def __str__(self) -> str:
        if self.clock is not None:
            return self.clock.strftime("%H:%M")
        if self.offset_minutes:
            sign = "+" if self.offset_minutes > 0 else "-"
            return f"{self.sun_event}{sign}{abs(self.offset_minutes)}"
        return str(self.sun_event)


def parse_time_spec(text: str | None) -> TimeSpec | None:
    """Parse "HH:MM", "sunset", "sunset-15" or "sunrise+30". Returns None if invalid."""
    if not text:
        return None
    match = _TIME_RE.match(text)
    if not match:
        return None
    if match.group("h") is not None:
        hour, minute = int(match.group("h")), int(match.group("m"))
        if hour > 23 or minute > 59:
            return None
        return TimeSpec(clock=time(hour, minute))
    offset = int(match.group("off") or 0)
    if match.group("sign") == "-":
        offset = -offset
    return TimeSpec(sun_event=match.group("sun").lower(), offset_minutes=offset)


def is_valid_time_spec(text: str | None) -> bool:
    """Whether text is an accepted on/off time."""
    return parse_time_spec(text) is not None


@dataclass(frozen=True)
class Rule:
    """How events whose title contains `match` should light the house."""

    id: str
    match: str
    snapshot: str
    days_before: int = 0
    days_after: int = 0
    priority: int = DEFAULT_PRIORITY
    on_time: str | None = None
    off_time: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Rule:
        return cls(
            id=str(data[RULE_ID]),
            match=str(data[RULE_MATCH]),
            snapshot=str(data[RULE_SNAPSHOT]),
            days_before=int(data.get(RULE_DAYS_BEFORE) or 0),
            days_after=int(data.get(RULE_DAYS_AFTER) or 0),
            priority=int(data.get(RULE_PRIORITY, DEFAULT_PRIORITY)),
            on_time=data.get(RULE_ON_TIME) or None,
            off_time=data.get(RULE_OFF_TIME) or None,
        )

    def matches(self, title: str) -> bool:
        needle = self.match.strip().casefold()
        return bool(needle) and needle in title.casefold()


@dataclass(frozen=True)
class CalEvent:
    """A calendar event reduced to its title and the local days it covers."""

    summary: str
    first_day: date
    last_day: date  # inclusive


def parse_event(raw: dict[str, Any], tz: tzinfo) -> CalEvent | None:
    """Convert one event from calendar.get_events into a CalEvent."""
    summary = str(raw.get("summary") or "").strip()
    start_raw, end_raw = raw.get("start"), raw.get("end")
    if not summary or not start_raw:
        return None
    start_s, end_s = str(start_raw), str(end_raw or start_raw)

    if len(start_s) == 10:  # all-day: end date is exclusive
        first = date.fromisoformat(start_s)
        end = date.fromisoformat(end_s[:10])
        last = max(first, end - timedelta(days=1))
        return CalEvent(summary, first, last)

    start_dt = _to_local(datetime.fromisoformat(start_s), tz)
    end_dt = _to_local(datetime.fromisoformat(end_s), tz)
    first = start_dt.date()
    last = end_dt.date()
    # An event ending exactly at midnight doesn't touch the next day.
    if end_dt > start_dt and end_dt.time() == time(0, 0) and last > first:
        last -= timedelta(days=1)
    return CalEvent(summary, first, max(first, last))


def _to_local(value: datetime, tz: tzinfo) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=tz)
    return value.astimezone(tz)


@dataclass(frozen=True)
class NightPlan:
    """What a given night should show."""

    night: date
    snapshot: str
    on_time: str
    off_time: str
    rule: Rule | None = None
    event: CalEvent | None = None

    @property
    def source(self) -> str:
        return self.event.summary if self.event else "Default"


def _window(rule: Rule, event: CalEvent) -> tuple[date, date]:
    return (
        event.first_day - timedelta(days=rule.days_before),
        event.last_day + timedelta(days=rule.days_after),
    )


def candidates(
    night: date, events: Iterable[CalEvent], rules: Iterable[Rule]
) -> list[tuple[Rule, CalEvent]]:
    """Every (rule, event) pair whose display window covers `night`, best first.

    Lower priority number wins; on a tie the shorter window wins, so a
    one-day game beats a two-week holiday display; then the earlier event.
    """
    rules = list(rules)
    found: list[tuple[Rule, CalEvent]] = []
    for event in events:
        for rule in rules:
            if not rule.matches(event.summary):
                continue
            start, end = _window(rule, event)
            if start <= night <= end:
                found.append((rule, event))

    def key(pair: tuple[Rule, CalEvent]) -> tuple:
        rule, event = pair
        start, end = _window(rule, event)
        return (rule.priority, (end - start).days, event.first_day, rule.match.casefold())

    return sorted(found, key=key)


def plan_night(
    night: date,
    events: Iterable[CalEvent],
    rules: Iterable[Rule],
    default_snapshot: str,
    default_on: str,
    default_off: str,
) -> NightPlan:
    """Decide the snapshot and on/off times for one night."""
    ranked = candidates(night, events, rules)
    if not ranked:
        return NightPlan(night, default_snapshot, default_on, default_off)
    rule, event = ranked[0]
    return NightPlan(
        night=night,
        snapshot=rule.snapshot,
        on_time=rule.on_time or default_on,
        off_time=rule.off_time or default_off,
        rule=rule,
        event=event,
    )


def lookup_range(night: date, rules: Iterable[Rule]) -> tuple[date, date]:
    """Dates to fetch from the calendar so every event that could cover `night` is seen.

    Returns (first day, day after the last day).
    """
    rules = list(rules)
    max_before = max((r.days_before for r in rules), default=0)
    max_after = max((r.days_after for r in rules), default=0)
    return night - timedelta(days=max_after), night + timedelta(days=max_before + 1)
