from hashlib import sha256

from app.jsoncodec import integer, text


def _optional_minute(payload):
    value = payload.get("minute")
    if value is None:
        return None
    return integer(value, "现场分钟")


def apply(command, payload, records, policy, context):
    selected = text(payload.get("route"), "导引段", 70)
    route = next((row for row in records if row["id"] == selected and row.get("kind") == "route"), None)
    if route is None:
        raise ValueError("没有该导引段")

    if command == "close-route":
        reason = text(payload.get("reason"), "停用原因", 100)
        minute = _optional_minute(payload)
        closed = {**route, "available": False, "closure": reason}
        if minute is not None:
            # Dated closure: availability is resolved by field minute, so a
            # clearance dated after this minute can still reopen the segment.
            closed["minute"] = minute
        else:
            closed.pop("minute", None)
        return {"changes": [closed], "response": {"closed": selected, "minute": minute}}

    if command == "record-clearance":
        actor = context["actor"]
        reference = text(payload.get("receipt"), "核验单号", 80)
        key = "TG-SC-" + sha256(f"{actor}\0{reference}".encode()).hexdigest()[:24]
        minute = integer(payload.get("minute"), "现场分钟")
        observed = {"id": key, "kind": "clearance", "route": selected,
                    "minute": minute, "available": True, "verified_by": actor}
        existing = next((row for row in records if row["id"] == key), None)
        if existing is not None and existing != observed:
            raise ValueError("核验单号已有其他内容")
        return {"changes": [] if existing else [observed],
                "response": {"clearance_id": key, "duplicate": existing is not None}}

    if command != "verify-arrival":
        raise ValueError("未知导引操作")
    actor = context["actor"]
    reference = text(payload.get("receipt"), "核验单号", 80)
    key = "TG-RC-" + sha256(f"{actor}\0{reference}".encode()).hexdigest()[:24]
    minute = integer(payload.get("minute"), "到达实测分钟")
    arrived = payload.get("arrived")
    if type(arrived) is not bool:
        raise ValueError("抵达状态须为布尔值")
    observed = {"id": key, "kind": "receipt", "route": selected, "arrived": arrived, "minute": minute,
                "verified_by": actor}
    existing = next((row for row in records if row["id"] == key), None)
    if existing is not None and existing != observed:
        raise ValueError("核验单号已有其他内容")
    return {"changes": [] if existing else [observed],
            "response": {"receipt_id": key, "duplicate": existing is not None}}
