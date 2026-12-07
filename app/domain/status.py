"""Field-time route status.

A route's availability at a given on-site minute is decided by the status
events whose field minute is at or before that minute. Storage order (ingest
sequence, arrival order) must never decide availability: a clearance that
arrives late but describes an *older* minute cannot unseal a segment that a
newer closure already sealed.

Rules:
- Each status event is ``(minute, open)``; ``minute=None`` means "in force from
  the beginning" (a permanent closure, e.g. a route withdrawn without a time).
- At query minute ``m`` only events with ``minute <= m`` (and permanent events)
  are in force. The event(s) with the greatest field minute decide.
- If a closure and a clearance share the greatest minute, the closure wins.
- A route is *pending* (待核) when status is not settled at ``m``: it is closed
  but a clearance is dated later, or it is open but a later-dated event could
  still change it. Pending routes are still reported so an operator can decide
  whether to wait.
"""

from dataclasses import dataclass

CLOSE_KINDS = frozenset({"closure", "close", "closed", "close-route", "block", "blocked",
                         "shut", "shutdown"})
OPEN_KINDS = frozenset({"clearance", "clear", "cleared", "open", "opened", "reopen", "reopened",
                        "release", "released", "clear-route", "open-route", "reopen-route",
                        "release-route", "unblock"})

# Sort key for permanent events: they take effect before any dated event. A
# permanent closure is still overridden by any later explicit clearance.
_PERMANENT = float("-inf")


@dataclass(frozen=True)
class State:
    available: bool
    status: str          # "open" | "closed" | "pending"
    pending: bool
    deciding_minute: object  # field minute that decided the state, or None


def event(record):
    """Return ``(route, minute, open)`` for a status record, else ``None``.

    ``minute`` is an int field minute or ``None`` when the record carries no
    time (a permanent status). ``open`` is True for a clearance, False for a
    closure.
    """
    if not isinstance(record, dict):
        return None
    kind = record.get("kind")
    if kind in ("route", "receipt"):
        # Route definitions are baseline data, never status events. Receipts are
        # arrival evidence, not availability signals.
        return None
    route = record.get("route")
    if not isinstance(route, str) or not route.strip():
        return None
    minute = record.get("minute")
    if type(minute) is not int:
        minute = None
    for key in ("available", "open", "opened"):
        value = record.get(key)
        if type(value) is bool:
            return route.strip(), minute, value
    if kind in OPEN_KINDS:
        return route.strip(), minute, True
    if kind in CLOSE_KINDS:
        return route.strip(), minute, False
    return None


def collect(records):
    """Group status events by route id."""
    events = {}
    for record in records:
        parsed = event(record)
        if parsed is not None:
            route, minute, open_ = parsed
            events.setdefault(route, []).append((minute, open_))
    return events


def _ordering(minute):
    return _PERMANENT if minute is None else minute


def resolve(events_for_route, minute, baseline_available=True):
    """Resolve availability for one route at field ``minute``."""
    if not events_for_route:
        return State(bool(baseline_available), "open" if baseline_available else "closed", False, None)

    in_force = [(m, open_) for m, open_ in events_for_route
                if m is None or m <= minute]
    future = [(m, open_) for m, open_ in events_for_route
              if m is not None and m > minute]

    if not in_force:
        # Nothing has happened yet. The baseline holds, but a known future
        # event still leaves the segment's status unsettled.
        state = "open" if baseline_available else "closed"
        return State(bool(baseline_available), state, bool(future), None)

    latest = max(_ordering(m) for m, _ in in_force)
    deciding = [open_ for m, open_ in in_force if _ordering(m) == latest]
    # A closure at the same minute wins over a clearance.
    open_now = all(deciding)
    deciding_minute = None if latest == _PERMANENT else latest

    # A later-dated clearance can still reopen a closed segment; a later-dated
    # closure can still close an open one. Either way the status is unsettled.
    settled = not future

    if open_now:
        return State(True, "open", not settled, deciding_minute)
    if any(open_ for _, open_ in future):
        # Currently closed but a later clearance is already known: wait it out.
        return State(False, "pending", True, deciding_minute)
    return State(False, "closed", False, deciding_minute)
