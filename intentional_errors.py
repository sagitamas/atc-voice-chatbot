"""
Intentional pilot errors - a training feature, kept separate from unintended errors.
The pilot's validated answer is changed by fixed rules (not by the LLM), so the error is exactly
the intended one, and it is logged as deliberate.
    wrong_value: one value is read back AND flown wrong (+1000 ft / +10 deg / +10 kt)
    no_reply: the pilot does not answer and does not fly the instruction
    incomplete_readback: one part of a combined instruction is left out of the readback (all are flown)
Modes: 
    forced: armed by the instructor for the next reply it fits
    random: a rate set by the instructor
"""

"""
Deliberate pilot errors - a training feature, kept separate from unintended errors.

The pilot's validated answer is changed by fixed rules (not by the LLM), so the error is exactly
the intended one, it can be tested, and it is logged as deliberate.

  wrong_value          one value is read back AND flown wrong
  no_reply             the pilot does not answer and does not fly the instruction
  incomplete_readback  one part of a combined instruction is left out of the readback (all parts are flown)

Modes:
  forced  armed by the instructor for the next reply it fits; always the smallest step up (repeatable)
  random  a rate set by the instructor; step size and direction chosen at random
"""
import random
import re

from aircraft_limits import limits_for
from phraseology import DIGIT_WORDS

TYPES = ("wrong_value", "no_reply", "incomplete_readback")
VALUE_TYPES = ("ALT", "HDG", "SPD") # commands whose value can be changed (not FREQ)
DELTAS = {"ALT": (1000, 2000), "HDG": (10, 20), "SPD": (10, 20)} # first = the step of a forced error

# Finding a value in the readback
def _words(ctype: str, value: int) -> str:
    """How the value is said in the readback: ALT 36000 -> 'three six zero', HDG 80 -> 'zero eight zero'."""
    digits = {"ALT": str(value // 100), "HDG": f"{value:03d}", "SPD": str(value)}[ctype]
    return " ".join(DIGIT_WORDS[d] for d in digits)

def _pattern(ctype: str, value: int) -> re.Pattern:
    """The value in the readback, digit by digit ('nine' and 'niner' both match)."""
    words = ["(?:nine|niner)" if w == "niner" else w for w in _words(ctype, value).split()]
    return re.compile(r"\b" + r"[\s-]+".join(words) + r"\b", re.IGNORECASE)

# The wrong value
def _wrong(ctype: str, value: int, varied: bool = False, limits: dict | None = None) -> int:
    """
    A plausible wrong value within the limits.
    Forced (varied=False): always the smallest step up. Random (varied=True): step and direction at random.
    """
    step = random.choice(DELTAS[ctype]) if varied else DELTAS[ctype][0]
    sign = random.choice((1, -1)) if varied else 1
    if ctype == "HDG":
        return (value + sign * step - 1) % 360 + 1 # stays within 1..360 (355 + 10 -> 5)
    lim = limits or limits_for(None) # the aircraft type's limits
    low, high = (1000, lim["max_alt_ft"]) if ctype == "ALT" else (lim["min_kt"], lim["max_kt"])
    new = value + sign * step
    return new if low <= new <= high else value - sign * step # outside the limits: the other direction

# The three errors
def wrong_value(out: dict, varied: bool = False, limits: dict | None = None) -> dict | None:
    """The first value found in the readback is changed in the readback AND in the command."""
    for i, c in enumerate(out["commands"]):
        if c["type"] not in VALUE_TYPES:
            continue
        pat = _pattern(c["type"], c["value"])
        if not pat.search(out["tts_text"]):
            continue
        new = _wrong(c["type"], c["value"], varied, limits)
        text = pat.sub(_words(c["type"], new), out["tts_text"], count=1)
        commands = [dict(x) for x in out["commands"]]
        commands[i]["value"] = new
        return {**out, "readback": text, "tts_text": text, "commands": commands}
    return None # no value found in the readback: the error does not fit

def no_reply(out: dict) -> dict:
    """No answer, and nothing is flown (the pilot did not hear the instruction)."""
    return {**out, "readback": "", "tts_text": "", "commands": []}

def incomplete_readback(out: dict) -> dict | None:
    """The part of the last command is left out of the readback; every command is still flown."""
    if len(out["commands"]) < 2:
        return None # only a combined instruction can be read back incompletely
    parts = [p.strip() for p in out["tts_text"].split(",")]
    for c in reversed(out["commands"]):
        if c["type"] not in VALUE_TYPES:
            continue
        pat = _pattern(c["type"], c["value"])
        hit = [i for i, p in enumerate(parts) if pat.search(p)]
        if hit and len(parts) > 2: # something must remain besides the callsign
            del parts[hit[0]]
            text = ", ".join(parts)
            return {**out, "readback": text, "tts_text": text}
    return None

# Choosing and applying an error
def apply(error_type: str, out: dict, varied: bool = False, limits: dict | None = None) -> dict | None:
    """The changed output, or None if this error does not fit this answer."""
    if error_type != "no_reply" and out.get("status") != "ACCEPT":
        return None # a wrong or incomplete readback needs an accepted instruction
    if error_type == "wrong_value":
        return wrong_value(out, varied, limits)
    if error_type == "no_reply":
        return no_reply(out)
    if error_type == "incomplete_readback":
        return incomplete_readback(out)
    return None

def decide(settings: dict | None, callsign: str, out: dict, last_was_error: bool, limits: dict | None = None):
    """
    settings (sent by the UI with the transmission): {"next": type | None, "aircraft": callsign | None, "rate": 0..1}
    last_was_error: the previous reply of this aircraft had a deliberate error.
    Returns (type, mode, changed output) or None.
    """
    if not settings:
        return None
    forced = settings.get("next")
    if forced and settings.get("aircraft") in (None, "", callsign):
        new = apply(forced, out, limits=limits)
        if new is not None:
            return forced, "forced", new
    rate = settings.get("rate") or 0
    if rate > 0 and not last_was_error and random.random() < rate:
        for type_value in random.sample(TYPES, len(TYPES)): # a random type that fits this answer
            new = apply(type_value, out, varied=True, limits=limits)
            if new is not None:
                return type_value, "random", new
    return None