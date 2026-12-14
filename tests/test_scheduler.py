"""Unit tests for the pure scheduling logic."""

from datetime import date, time
from zoneinfo import ZoneInfo

from custom_components.govee_light_scheduler.scheduler import (
    CalEvent,
    Rule,
    lookup_range,
    parse_event,
    parse_time_spec,
    plan_night,
)

TZ = ZoneInfo("America/Detroit")


def rule(match, snapshot, before=0, after=0, priority=50, on=None, off=None, rid=None):
    return Rule(rid or match, match, snapshot, before, after, priority, on, off)


def ev(summary, first, last=None):
    return CalEvent(summary, first, last or first)


def test_time_specs():
    assert parse_time_spec("23:00").clock == time(23, 0)
    assert parse_time_spec("7:05").clock == time(7, 5)
    s = parse_time_spec(" Sunset - 15 ")
    assert (s.sun_event, s.offset_minutes) == ("sunset", -15)
    assert parse_time_spec("sunrise+30").offset_minutes == 30
    assert str(parse_time_spec("sunset-15")) == "sunset-15"
    for bad in ("", None, "25:00", "12:60", "dusk", "sunset*5", "8pm"):
        assert parse_time_spec(bad) is None


def test_all_day_event_end_is_exclusive():
    e = parse_event({"summary": "Halloween", "start": "2026-10-31", "end": "2026-11-01"}, TZ)
    assert (e.first_day, e.last_day) == (date(2026, 10, 31), date(2026, 10, 31))
    e = parse_event({"summary": "Trip", "start": "2026-12-01", "end": "2026-12-04"}, TZ)
    assert e.last_day == date(2026, 12, 3)


def test_timed_event_local_dates():
    # 8:20 PM Eastern game, stored in UTC (next day) -> still Oct 4 locally
    e = parse_event(
        {"summary": "Lions at Panthers", "start": "2026-10-05T00:20:00+00:00", "end": "2026-10-05T03:30:00+00:00"},
        TZ,
    )
    assert (e.first_day, e.last_day) == (date(2026, 10, 4), date(2026, 10, 4))
    # ends exactly at midnight -> doesn't spill into next day
    e = parse_event({"summary": "x", "start": "2026-10-04T20:00:00-04:00", "end": "2026-10-05T00:00:00-04:00"}, TZ)
    assert e.last_day == date(2026, 10, 4)
    assert parse_event({"summary": "", "start": "2026-10-04"}, TZ) is None


def test_match_is_case_insensitive_contains():
    r = rule("lions", "Lions Blue")
    assert r.matches("Detroit LIONS vs Packers")
    assert not r.matches("Vikings vs Packers")
    assert not rule("  ", "x").matches("anything")


RULES = [
    rule("Halloween", "Spooky", before=13),
    rule("Christmas", "Xmas", before=13, on="sunset-30", off="01:00"),
    rule("Lions", "Lions Blue", priority=50),
    rule("Vikings", "Purple", priority=60),
    rule("Thanksgiving", "Harvest", before=2, priority=10),
]
EVENTS = [
    ev("Halloween", date(2026, 10, 31)),
    ev("Lions vs Packers", date(2026, 10, 25)),
    ev("Christmas Day", date(2026, 12, 25)),
    ev("Lions at Vikings", date(2026, 12, 20)),
    ev("Thanksgiving", date(2026, 11, 26)),
    ev("Lions vs Bears", date(2026, 11, 26)),
]


def plan(night):
    return plan_night(night, EVENTS, RULES, "Warm White", "sunset", "23:00")


def test_default_when_nothing_matches():
    p = plan(date(2026, 11, 5))
    assert (p.snapshot, p.source, p.on_time, p.off_time, p.rule) == (
        "Warm White", "Default", "sunset", "23:00", None
    )


def test_days_before_window():
    assert plan(date(2026, 10, 18)).snapshot == "Spooky"   # 13 days before
    assert plan(date(2026, 10, 17)).snapshot == "Warm White"
    assert plan(date(2026, 11, 1)).snapshot == "Warm White"  # no days after


def test_shorter_window_wins_tie():
    p = plan(date(2026, 10, 25))
    assert (p.snapshot, p.source) == ("Lions Blue", "Lions vs Packers")


def test_lower_priority_number_wins():
    # "Lions at Vikings" matches both rules; Lions has priority 50 < 60
    assert plan(date(2026, 12, 20)).snapshot == "Lions Blue"
    # Thanksgiving priority 10 beats the Lions game on the same day
    assert plan(date(2026, 11, 26)).snapshot == "Harvest"


def test_override_times_and_fallback():
    p = plan(date(2026, 12, 15))
    assert (p.snapshot, p.on_time, p.off_time) == ("Xmas", "sunset-30", "01:00")
    p = plan(date(2026, 10, 20))
    assert (p.on_time, p.off_time) == ("sunset", "23:00")


def test_lookup_range_covers_windows():
    first, after_last = lookup_range(date(2026, 10, 20), RULES)
    assert first == date(2026, 10, 20)           # no rule has days_after
    assert after_last == date(2026, 11, 3)       # 13 days before + 1
    assert lookup_range(date(2026, 1, 1), []) == (date(2026, 1, 1), date(2026, 1, 2))
