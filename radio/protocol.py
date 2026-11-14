"""
The radio bus protocol: JSON messages over ZeroMQ (TCP underneath).
"""
import json
import uuid
from datetime import datetime, timezone

FREQ_PREFIX = "freq|"
SYS_TOPIC = "sys|"
TYPES = ("transmission", "result", "status")

def freq_topic(freq: str | None) -> str:
    """
    The topic of a frequency: 
        '133.205' -> 'freq|133.205|'
        None -> every frequency ('freq|').
    """
    return FREQ_PREFIX if freq is None else f"{FREQ_PREFIX}{freq}|"

def new_message(type: str, role: str, station: str, freq: str | None = None, text: str | None = None,
                to: str | None = None, in_reply_to: str | None = None, data: dict | None = None) -> dict:
    """
    id: unique id
    type: 
        transmission(spoken on the radio: everyone on the frequency hears it)
        result(not spoken: an outcome for the requester (e.g. nobody answered)
        status(heartbeat of a station (topic "sys|")
    ts: UTC time
    freq: frequency, e.g. "133.205" (None for status)
    from: {"role": ..., "station": ...}
        role: "controller" or "pilot" (who speaks on the radio)
        or "pilot_engine" or "controller_engine" or "ui" (station heartbeats)
                    station: radio identity ("Budapest Control", "WZZ9655", "pilot-engine@pc1")
    to: the addressee as spoken ("Budapest Control", "WZZ9655") or None
    text: what was said (transmission), or None
    in_reply_to: id of the message this one answers, or None
    data: extra machine data (dict), e.g. the pilot's decision and the commands it flew
    """
    if type not in TYPES:
        raise ValueError(f"Unknown message type: {type}")
    return {"id": uuid.uuid4().hex, "type": type,
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "freq": freq, "from": {"role": role, "station": station}, "to": to, "text": text,
            "in_reply_to": in_reply_to, "data": data or {}}

def encode(msg: dict) -> list[bytes]:
    """Message -> the two ZMQ frames [topic, JSON]."""
    topic = SYS_TOPIC if msg["type"] == "status" else freq_topic(msg["freq"])
    return [topic.encode(), json.dumps(msg, ensure_ascii=False).encode("utf-8")]

def decode(frames: list[bytes]) -> dict | None:
    """The two ZMQ frames -> message (None if it is not a valid message)."""
    if len(frames) != 2:
        return None
    try:
        msg = json.loads(frames[1].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(msg, dict) or msg.get("type") not in TYPES:
        return None
    return msg
