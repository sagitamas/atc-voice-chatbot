"""
The shared LLM engine of the AI participants. One code path for every role.
"""
import re
import json
import time
import config
from aircraft_limits import limits_for
from llm_roles import LLMResult, PilotRole, Role
from phraseology import to_speech

def extract_json(raw: str) -> dict:
    """The answer of the model as a dict in JSON format."""
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"The answer is not a JSON object: {data}")
    return data

def validate_commands(commands, allowed, warnings: list, limits: dict | None = None) -> list:
    """
    Keeps the commands whose type is in `allowed` (the role's command types), the others are dropped with a warning.
    """
    valid = []
    if not isinstance(commands, list):
        warnings.append("commands is not a list")
        return valid
    for c in commands:
        if not isinstance(c, dict):
            warnings.append(f"Invalid command item: {c}")
            continue
        ctype = str(c.get("type", "")).upper()
        if ctype not in allowed:
            warnings.append(f"Unknown command: {ctype}")
            continue
        value = _frequency(c.get("value")) if ctype == "FREQ" else _number(c.get("value"))
        if value is None:
            warnings.append(f"Invalid value: {c}")
            continue
        value = _in_range(ctype, value, warnings, limits)
        if value is not None:
            valid.append({"type": ctype, "value": value})
    return valid


def _number(value) -> int | None:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _frequency(value) -> str | None:
    """'120.38' / 120.38 / '120.380' -> '120.380'; anything else -> None."""
    m = re.fullmatch(r"\s*(1[1-3]\d)\.(\d{1,3})\s*", str(value))
    return f"{m.group(1)}.{m.group(2):0<3}" if m else None


def _in_range(ctype: str, value, warnings: list, limits: dict | None = None):
    """The value corrected / checked for its command type, or None (dropped).
    limits: the aircraft type's limits (aircraft_limits.limits_for); None = the defaults in config.py."""
    lim = limits or limits_for(None)
    if ctype == "ALT":
        if value < 1000:
            warnings.append(f"ALT {value} -> interpreted as a flight level: {value * 100}")
            value *= 100
        ok = 0 <= value <= lim["max_alt_ft"]
    elif ctype == "HDG":
        value = 360 if value == 0 else value
        ok = 1 <= value <= 360
    elif ctype == "SPD":
        ok = lim["min_kt"] <= value <= lim["max_kt"]
    elif ctype == "FREQ":
        ok = True
    else:
        ok = False
    if not ok:
        warnings.append(f"{ctype} out of range: {value}")
    return value if ok else None


# The engine class
class LLMEngine:
    """Groq LLM wrapper shared by the AI pilot and the AI controller"""
    def __init__(self, api_key: str, model: str = config.LLM_MODEL,
                 temperature: float = 0.1, max_tokens: int = 600,
                 role: Role | None = None, client=None):
        """
        role: the default role of this engine (PilotRole if not given).
        """
        if client is None:
            from groq import Groq
            client = Groq(api_key=api_key)
        self.client = client
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.role = role or PilotRole()

    def _call(self, messages: list) -> str:
        """one call of the llm with the given message and return the raw text answer"""
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            response_format={"type": "json_object"},
            reasoning_effort="none",
        )
        return (resp.choices[0].message.content or "").strip()

    def run(self, context: dict, text: str, role: Role | None = None):
        """
        context: what the role's prompt needs (pilot: the aircraft state; controller: sector,
                 aircraft, traffic, history ...); text: what was said to this participant.
        Returns the role's answer object (PilotResponse / ControllerResponse).
        """
        role = role or self.role
        messages = [{"role": "system", "content": role.build_prompt(context)},
                    {"role": "user", "content": role.user_message(text)}]
        t0 = time.perf_counter()
        r = LLMResult()
        try:
            r.raw = self._call(messages)
        except Exception as e:
            r.error = f"API error: {e}"
        if r.error is None:
            self._parse(r, role, role.limits(context))
        r.latency_ms = int((time.perf_counter() - t0) * 1000)
        return role.respond(r, to_speech(r.text) if r.text else "")

    @staticmethod
    def _parse(r: LLMResult, role: Role, limits: dict | None = None):
        """JSON -> text, label, commands, role rules (fills r)."""
        try:
            r.data = extract_json(r.raw)
        except (ValueError, json.JSONDecodeError) as e:
            r.error = f"JSON parse error: {e}"
            r.text = ""
            r.label = role.default_label
            return
        r.text = str(r.data.get(role.text_field) or "").strip()
        r.label = role.check_label(r.data.get(role.label_field), r.warnings)
        r.commands = validate_commands(r.data.get("commands") or [], role.commands, r.warnings, limits)
        role.apply_rules(r)
