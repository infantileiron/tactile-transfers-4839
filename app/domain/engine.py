from .calibration import parameters, recent_evidence, route_request
from . import status


def _status_events(row, grouped):
    """Status timeline entries for a route row.

    A route row that carries an explicit ``minute`` is itself a status event at
    that field time, so its ``available`` flag is never treated as a timeless
    baseline. A timeless ``available=False`` row (a legacy closure) is a
    permanent event; a timeless ``available=True`` row is merely the open
    baseline and contributes no event.
    """
    events = list(grouped.get(row["id"], ()))
    minute = row.get("minute")
    available = row.get("available")
    if type(minute) is int:
        events.append((minute, available is True))
    elif available is not True:
        events.append((None, False))
    return events


def _build(row, state, trials, arrivals, prior_tries, prior_rate, cost):
    key = row["id"]
    arrived = (arrivals[key] + prior_tries * prior_rate) / (trials[key] + prior_tries)
    return {"id": key, "title": row.get("title", key), "minutes": row["minutes"],
            "guided_by": row.get("guides"), "evidence": trials[key],
            "estimated_arrival": round(arrived, 6),
            "basis": "local_receipts" if trials[key] else "baseline",
            "score": round(arrived - cost * row["minutes"], 6),
            "status": state.status, "pending": state.pending,
            "deciding_minute": state.deciding_minute}


def evaluate(query, records, policy, context):
    start, end, minute, requirements = route_request(query)
    prior_tries, prior_rate, cost, lookback = parameters(policy)
    trials, arrivals = recent_evidence(records, minute, lookback)
    grouped = status.collect(records)
    items, pending = [], []
    degraded = 0
    for row in records:
        if row.get("kind") != "route" or (row.get("from"), row.get("to")) != (start, end):
            continue
        travel = row.get("minutes")
        guides = row.get("guides")
        if type(travel) is not int or travel <= 0 or not isinstance(guides, list) or not all(
            isinstance(value, str) for value in guides
        ):
            degraded += 1
            continue
        if requirements - set(guides):
            continue
        state = status.resolve(_status_events(row, grouped), minute)
        entry = _build(row, state, trials, arrivals, prior_tries, prior_rate, cost)
        if state.available:
            items.append(entry)
        # A pending route needs the leader's judgement: report it whether it is
        # currently open (a later closure is known) or currently closed but
        # waiting on a later-dated clearance.
        if state.pending:
            pending.append(entry)
        # A closed segment with no pending clearance is simply not offered.
    items.sort(key=lambda item: (-item["score"], item["minutes"], item["id"]))
    pending.sort(key=lambda item: (-item["score"], item["minutes"], item["id"]))
    return {"items": items, "pending": pending, "degraded_routes": degraded,
            "receipt_window_minutes": lookback}
