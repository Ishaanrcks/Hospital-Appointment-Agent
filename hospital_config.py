"""Hospital operating hours + current-date/time helpers — single source of truth.

The voice agent has no innate sense of "today" or "opening hours"; this module
supplies both, and db.py enforces them (no slot offered or booked in the past
or outside hours).

Override via environment (optional):
  HOSPITAL_NAME          default "City Hospital"
  HOSPITAL_OPEN          default "09:00"   (HH:MM, 24-hour)
  HOSPITAL_CLOSE         default "17:00"
  HOSPITAL_CLOSED_DAYS   default ""        e.g. "6" = closed Sun, "5,6" = closed Sat+Sun
                                           (0=Mon … 6=Sun, Python weekday())
"""
import datetime as _dt
import os

HOSPITAL_NAME = os.environ.get("HOSPITAL_NAME", "City Hospital")
OPEN_TIME     = os.environ.get("HOSPITAL_OPEN", "09:00")
CLOSE_TIME    = os.environ.get("HOSPITAL_CLOSE", "17:00")
CLOSED_DAYS   = {int(x) for x in os.environ.get("HOSPITAL_CLOSED_DAYS", "").split(",")
                 if x.strip().isdigit()}

_DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday",
              "Friday", "Saturday", "Sunday"]
WEEKDAY_NAMES = _DAY_NAMES   # public alias (0=Mon .. 6=Sun)


def now():
    return _dt.datetime.now()


def _hhmm(s):
    h, m = str(s).split(":")[:2]
    return _dt.time(int(h), int(m))


def is_open_on(date_str):
    """Is the appointment desk open at all on this YYYY-MM-DD date?"""
    try:
        return _dt.date.fromisoformat(date_str).weekday() not in CLOSED_DAYS
    except (ValueError, TypeError):
        return False


def is_open_at(date_str, time_str):
    """Open on this date AND within hours at this HH:MM time?"""
    if not is_open_on(date_str):
        return False
    try:
        return _hhmm(OPEN_TIME) <= _hhmm(time_str) < _hhmm(CLOSE_TIME)
    except (ValueError, TypeError):
        return False


def is_future(date_str, time_str):
    """Is this date+time still ahead of now (not already past)?"""
    try:
        slot_dt = _dt.datetime.combine(_dt.date.fromisoformat(date_str), _hhmm(time_str))
    except (ValueError, TypeError):
        return False
    return slot_dt > now()


def slot_is_bookable(date_str, time_str):
    """(ok: bool, reason: str) — combined past + hours check for a slot."""
    if not is_future(date_str, time_str):
        return False, "slot_in_past"
    if not is_open_at(date_str, time_str):
        return False, "outside_hours"
    return True, ""


def hours_sentence():
    if CLOSED_DAYS:
        closed = ", ".join(_DAY_NAMES[i] for i in sorted(CLOSED_DAYS))
        return f"Appointment desk hours are {OPEN_TIME} to {CLOSE_TIME} (closed {closed})."
    return f"Appointment desk hours are {OPEN_TIME} to {CLOSE_TIME}, every day."


def now_context():
    """One-paragraph time briefing for the system prompt."""
    n = now()
    today = n.strftime("%Y-%m-%d")
    open_now = is_open_at(today, n.strftime("%H:%M"))
    return (
        f"Current date and time: {_DAY_NAMES[n.weekday()]}, {today}, {n.strftime('%H:%M')}. "
        f"{hours_sentence()} The desk is currently {'OPEN' if open_now else 'CLOSED'}. "
        f"Resolve relative dates ('today', 'tomorrow', 'next Monday') against the current date. "
        f"Never offer or book an appointment in the past or outside opening hours; "
        f"if the caller asks for one, say so and suggest the next available time."
    )


def current_datetime_dict():
    n = now()
    today = n.strftime("%Y-%m-%d")
    return {
        "ok": True,
        "hospital": HOSPITAL_NAME,
        "date": today,
        "day_of_week": _DAY_NAMES[n.weekday()],
        "time": n.strftime("%H:%M"),
        "datetime": n.strftime("%Y-%m-%d %H:%M:%S"),
        "tomorrow": (n + _dt.timedelta(days=1)).strftime("%Y-%m-%d"),
        "hospital_open_now": is_open_at(today, n.strftime("%H:%M")),
        "hours": {"open": OPEN_TIME, "close": CLOSE_TIME,
                  "closed_days": sorted(_DAY_NAMES[i] for i in CLOSED_DAYS)},
    }


if __name__ == "__main__":
    import json
    print(now_context())
    print()
    print(json.dumps(current_datetime_dict(), indent=2))
