"""
The roles the shared LLM engine (llm_engine.py) can play. The engine runs the same steps for
every role - build the messages, call the model, extract the JSON, check the label, validate
the commands, make the speakable text - and asks the role only for what differs:

                     PilotRole                         ControllerRole
  user message       ATC: "<instruction>"              PILOT: "<transmission>"
  text field         "readback"                        "reply"
  label field        "status" (4 values)               "intent" (9 values)
  allowed commands   ALT, HDG, SPD, FREQ               ALT, HDG, SPD (a handover has its own field)
  unknown label      SAY_AGAIN (the safe default)      None (unchanged behaviour)
  role rules         commands only with ACCEPT         a "handover" object may come along
  result             PilotResponse                     ControllerResponse
"""

from dataclasses import asdict, dataclass, field
from controller_prompts import build_controller_prompt
from pilot_prompts import build_pilot_prompt
from aircraft_limits import limits_for


@dataclass
class LLMResult:
    """The role-independent outcome of one LLM call"""
    text: str = "" # the spoken text field (readback / reply)
    label: str | None = None # the checked label (status / intent)
    commands: list = field(default_factory=list) # validated commands
    data: dict = field(default_factory=dict) # the whole parsed JSON (for role-specific fields)
    raw: str = "" # the model's unmodified output
    latency_ms: int = 0
    error: str | None = None
    warnings: list = field(default_factory=list)


@dataclass
class PilotResponse:
    readback: str = "" # the model's readback (for display)
    tts_text: str = ""  # speakable form, read out by the TTS
    status: str = "SAY_AGAIN"
    commands: list = field(default_factory=list) # [{"type": "ALT", "value": 37000}, ...]
    raw: str = "" # raw LLM output
    latency_ms: int = 0
    error: str | None = None
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def output(self) -> dict:
        """Final output of the system (JSON-serialisable): this goes to the TTS and the simulator."""
        return {"readback": self.readback, "tts_text": self.tts_text,
                "status": self.status, "commands": self.commands}


@dataclass
class ControllerResponse:
    reply: str = "" # what the controller says ("" = stays silent)
    tts_text: str = ""
    intent: str | None = None
    commands: list = field(default_factory=list) # the commands of the clearance (for the pilot's autopilot)
    handover: dict | None = None # {"sector": ..., "frequency": ...} or None
    raw: str = ""
    latency_ms: int = 0
    error: str | None = None
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


class Role:
    """Base class: everything that differs between the AI participants."""
    name = "base"
    user_prefix = "" # 'ATC' -> the user message is: ATC: "<text>"
    text_field = "text" # the JSON field with what is said
    label_field = "label" # the JSON field with the decision / intent
    labels: frozenset = frozenset()
    default_label: str | None = None # used when the model's label is missing or unknown
    commands: frozenset = frozenset() # the command types this role may give (others are dropped)
    upper_labels = True # labels are compared in upper case ("say again" -> "SAY_AGAIN")

    def build_prompt(self, context: dict) -> str:
        raise NotImplementedError

    def user_message(self, text: str) -> str:
        return f'{self.user_prefix}: "{text}"'

    def limits(self, context: dict) -> dict | None:
        """The performance limits the commands are checked against (None = the defaults in config.py)."""
        return None

    # label
    def check_label(self, value, warnings: list) -> str | None:
        """The model's label if it is allowed, else the role's default (with a warning)."""
        label = str(value or "").strip().replace(" ", "_")
        label = label.upper() if self.upper_labels else label.lower()
        if label in self.labels:
            return label
        warnings.append(f"Unknown {self.label_field}: {value!r} -> {self.default_label}")
        return self.default_label

    # role rules + the role's answer object
    def apply_rules(self, result: LLMResult):
        """Role-specific consistency rules (may change result.commands / add warnings)."""

    def respond(self, result: LLMResult, tts_text: str):
        raise NotImplementedError


def _in_heading_range(value) -> bool:
    """True if the value is a heading that exists (1-360 degrees)."""
    try:
        return 1 <= float(value) <= 360
    except (TypeError, ValueError):
        return False


class PilotRole(Role):
    """The AI pilot: always answers; commands only when it accepts."""
    name = "pilot"
    user_prefix = "ATC"
    text_field = "readback"
    label_field = "status"
    labels = frozenset({"ACCEPT", "UNABLE", "SAY_AGAIN", "ACKNOWLEDGE"})
    default_label = "SAY_AGAIN" # a pilot who is not sure asks again
    commands = frozenset({"ALT", "HDG", "SPD", "FREQ"}) # FREQ: frequency change ("contact ...") - the pilot tunes

    def build_prompt(self, context: dict):
        return build_pilot_prompt(context)

    def limits(self, context: dict) -> dict:
        return limits_for(context.get("type")) # the limits of the addressed aircraft's type

    def apply_rules(self, result: LLMResult):
        given = [c for c in result.data.get("commands") or [] if isinstance(c, dict)]
        dropped = len(given) > len(result.commands) # the validation rejected at least one command
        # a value that does not exist at all - a frequency the validation rejected, or a heading outside 001-360 -
        # is probably misheard: the pilot asks again (as the prompt says for a heading of 420)
        freq_dropped = (any(str(c.get("type", "")).upper() == "FREQ" for c in given)
                        and not any(c["type"] == "FREQ" for c in result.commands))
        heading_invalid = any(str(c.get("type", "")).upper() == "HDG" and not _in_heading_range(c.get("value"))
                              for c in given)
        # an accepted instruction with a rejected value is neither flown nor accepted (all or nothing):
        # a non-existent value -> SAY_AGAIN, a level/speed outside the aircraft's limits -> UNABLE
        if result.label == "ACCEPT" and dropped:
            result.label = "SAY_AGAIN" if (freq_dropped or heading_invalid) else "UNABLE"
            result.warnings.append(f"ACCEPT, but the validation rejected a command -> {result.label}")
            result.commands = []
        if result.label == "ACCEPT" and not result.commands:
            result.warnings.append("ACCEPT, but no valid command")
        if result.label != "ACCEPT" and result.commands:
            result.warnings.append(f"Commands came with {result.label}, discarded")
            result.commands = []
        # the spoken text must match the decision (a safety check - the prompt already asks for it):
        # with UNABLE / SAY_AGAIN the pilot must not sound as if it accepted
        prefix = {"UNABLE": "Unable", "SAY_AGAIN": "Say again"}.get(result.label)
        if prefix and not result.text.lower().startswith(prefix.lower()):
            callsign = result.text.rsplit(",", 1)[-1].strip() if "," in result.text else ""
            result.warnings.append(f"{result.label}, but the readback was {result.text!r}: replaced")
            result.text = prefix + (f", {callsign}" if callsign else "")

    def respond(self, result: LLMResult, tts_text: str) -> PilotResponse:
        return PilotResponse(readback=result.text, tts_text=tts_text,
                             status=result.label or self.default_label, commands=result.commands,
                             raw=result.raw, latency_ms=result.latency_ms, error=result.error,
                             warnings=result.warnings)


class ControllerRole(Role):
    """The AI controller: may stay silent (correct readback); never flies the aircraft itself."""
    name = "controller"
    user_prefix = "PILOT"
    text_field = "reply"
    label_field = "intent"
    labels = frozenset({"identified", "clearance", "unable", "say_again", "handover", "readback_correct",
                        "readback_wrong", "acknowledge", "radio_check"})
    default_label = None
    commands = frozenset({"ALT", "HDG", "SPD"})
    upper_labels = False

    def build_prompt(self, context: dict):
        return build_controller_prompt(context)
    
    def respond(self, result: LLMResult, tts_text: str) -> ControllerResponse:
        handover = result.data.get("handover")
        failed = result.error is not None
        return ControllerResponse(reply="" if failed else result.text, tts_text="" if failed else tts_text,
                                  intent=result.label, commands=result.commands,
                                  handover=handover if isinstance(handover, dict) else None,
                                  raw=result.raw, latency_ms=result.latency_ms, error=result.error,
                                  warnings=result.warnings)
