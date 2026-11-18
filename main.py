"""
ATC Voice Chatbot
"""

import json
import socket
from datetime import datetime
from pathlib import Path

import config
import sectors as S
from bluesky_connector import BlueSkyConnector
from radio.protocol import new_message
from radio_channel import RadioChannel
from stt_engine import Recorder, Transcript, build_prompt, create_stt, speech_problem
from tts_engine import TTSEngine, find_output_device

LOG_FILE = Path(__file__).parent / "logs" / "interactions.jsonl"
UNKNOWN_STATION = "UNKNOWN" # the sender of a pilot transmission whose callsign was not recognised


class ATCVoiceChatbot:
    """
    Flow:
      [voice → radio channel → STT] → ATC instruction → callsign recognised from the text (among active aircraft)
      → radar highlight → aircraft state (ZMQ) → LLM (Groq)
      → readback + JSON → TTS → BlueSky command (if ACCEPT)
    """

    def __init__(self, tts_enabled: bool | None = None):
        self.bluesky = BlueSkyConnector(
            zmq_host=config.ZMQ_HOST,
            tcp_host=config.BS_HOST,
            tcp_port=config.BS_PORT,
        )
        self.tts = TTSEngine(
            model_dir=config.PIPER_MODEL_DIR,
            model_name=config.PIPER_MODEL_NAME,
            enabled=config.TTS_ENABLED if tts_enabled is None else tts_enabled,
            output_dir=config.TTS_OUTPUT_DIR,
            output_device=find_output_device(config.AUDIO_OUTPUT_DEVICE),
        )
        self._radio = None
        self.recorder = None
        self.radio_channel = RadioChannel.from_config()
        # Selectable STT models (config.STT_MODELS); each backend is created on first use
        self.stt_models: dict = config.STT_MODELS
        self.stt_key: str | None = None
        self._stt_cache: dict = {}
        if config.STT_ENABLED and self.stt_models:
            self.stt_key = config.STT_DEFAULT_MODEL
            self.recorder = Recorder(sample_rate=config.STT_SAMPLE_RATE)

    # STT model selection
    @property
    def stt(self):
        """The currently selected STT backend (None if STT is disabled)."""
        return self.get_stt(self.stt_key) if self.stt_key else None

    def get_stt(self, key: str):
        """Returns the backend of an STT_MODELS entry, creating it on first use."""
        if key not in self._stt_cache:
            spec = self.stt_models[key]
            kwargs = {"api_key": config.GROQ_API_KEY} if spec["backend"] == "groq" else {}
            self._stt_cache[key] = create_stt(spec["backend"], spec["model"],
                                              config.STT_LANGUAGE, **kwargs)
        return self._stt_cache[key]

    def select_stt(self, key: str):
        """Switches the STT model (a key of config.STT_MODELS)."""
        if key not in self.stt_models:
            raise ValueError(f"Unknown STT model: {key}. Available: {list(self.stt_models)}")
        self.stt_key = key

    def transcribe(self, wav_bytes: bytes, duration_s: float = 0.0,
                   callsigns: list[str] | None = None, model_key: str | None = None) -> Transcript:
        """
        Recording -> radio channel (narrowband + noise, see radio_channel.py) -> STT.
        model_key: an STT_MODELS key (default: the selected model).
        The airlines in the simulation go into the Whisper prompt.
        """
        if not self.stt_key:
            return Transcript(error="STT is disabled (config.STT_ENABLED / STT_MODELS)")
        if model_key and model_key != self.stt_key:
            self.select_stt(model_key)
        problem = speech_problem(wav_bytes, config.STT_MIN_LEVEL,
                                 config.STT_MIN_DURATION_S)
        if problem:
            return Transcript(backend=self.stt.name, model=self.stt.model,
                              duration_s=round(duration_s, 2), error=problem)
        if not callsigns:
            callsigns = [a["callsign"] for a in (self.bluesky.list_aircraft() or [])]
        radio_wav = self.radio_channel.apply_wav(wav_bytes) if wav_bytes else wav_bytes
        t = self.stt.transcribe(radio_wav, build_prompt(callsigns))
        t.duration_s = round(duration_s, 2)
        t.radio = self.radio_channel.to_dict() if self.radio_channel.enabled else None
        save_dir = config.STT_SAVE_DIR
        if save_dir and wav_bytes:
            Path(save_dir).mkdir(parents=True, exist_ok=True)
            stem = Path(save_dir) / f"{datetime.now():%Y%m%d_%H%M%S}"
            stem.with_suffix(".wav").write_bytes(wav_bytes)
            if self.radio_channel.enabled:
                stem.with_name(stem.name + "_radio.wav").write_bytes(radio_wav)
        return t

    def highlight(self, callsign: str, pan: bool = False) -> bool:
        """Highlight an aircraft on the radar (the previous highlight is cleared)."""
        return self.bluesky.highlight(callsign,
                                      color=config.HIGHLIGHT_COLOR,
                                      default_color=config.DEFAULT_AC_COLOR,
                                      pan=pan)

    # The radio bus
    @property
    def radio(self):
        """This app's station on the radio bus (created on first use; listens to every frequency)."""
        if self._radio is None:
            from radio.client import RadioClient
            self._radio = RadioClient(role="ui", station=f"ui@{socket.gethostname()}", listen_all=True)
        return self._radio

    def _ask_pilot_engine(self, instruction: str, execute: bool) -> dict:
        """The instruction goes out on the practice frequency; the pilot engine answers."""
        msg = new_message("transmission", "controller", "Budapest Control", freq=config.PRACTICE_FREQUENCY,
                          text=instruction, data={"execute": execute})
        # No pilot engine heard on the bus -> don't wait the full timeout for an answer that won't come
        online = self.radio.wait_for("pilot_engine", timeout=3.0)
        reply = self.radio.request(msg, timeout=config.ENGINE_TIMEOUT_S if online else 3.0)
        if reply is None:
            return {"callsign": None, "error": "The pilot engine is not running (start_app.bat starts it, or: "
                                              "python -m radio.bus and python -m engines.pilot)." if not online else
                                              f"The pilot engine did not answer within {config.ENGINE_TIMEOUT_S} s."}
        return (reply.get("data") or {}).get("result") or {"callsign": None, "error": "Empty answer from the pilot engine"}

    # One instruction
    def handle(self, instruction: str, speak: bool = True, execute: bool = True,
               transcript: Transcript | None = None) -> dict:
        """
        Process one ATC instruction end to end: the pilot engine answers over the radio bus;
        here the aircraft is highlighted, the readback spoken and everything logged.

        Who is addressed: recognised from the callsign in the instruction text by
        callsign_resolver ("Wizz Air one seven zero zero, ...").
        transcript: the STT result if the instruction came from voice (for logging)

        Returns: dict - callsign, instruction, state, response (PilotResponse dict),
                        executed (stack commands sent), error
        """
        result = {"time": datetime.now().isoformat(timespec="seconds"),
                  "callsign": None, "instruction": instruction,
                  "state": None, "response": None, "executed": [], "error": None}
        if transcript is not None:
            result["stt"] = transcript.to_dict()

        result.update(self._ask_pilot_engine(instruction, execute))

        if result.get("callsign"):
            self.highlight(result["callsign"], pan=True)
        tts_text = (result.get("output") or {}).get("tts_text")
        if speak and tts_text:
            self.tts.speak(tts_text)
        self._log(result)
        return result

    def _ask_controller_engine(self, text: str, callsign: str | None, freq: str) -> dict:
        """The transmission goes out on `freq` as the pilot of `callsign`; the controller engine answers."""
        sector = S.by_frequency(freq)
        msg = new_message("transmission", "pilot", callsign or UNKNOWN_STATION, freq=freq, text=text,
                          to=sector["callsign"] if sector else None, data={"human": True})
        # No controller engine works this frequency -> the transmission still goes out (others may
        # hear it), but don't wait the full timeout for an answer that won't come
        online = self.radio.wait_for("controller_engine", timeout=3.0,
                                     match=lambda m: freq in (m["data"].get("frequencies") or []))
        reply = self.radio.request(msg, timeout=config.ENGINE_TIMEOUT_S if online else 2.0)
        if reply is None:
            if sector and sector.get("role", "own") != "own":
                reason = f"no AI controller works {sector['callsign']} {freq} - choose a Budapest frequency."
            elif not online:
                reason = ("the controller engine is not running (start_app.bat starts it, or: "
                          "python -m engines.controller).")
            else:
                reason = f"the controller engine did not answer within {config.ENGINE_TIMEOUT_S} s."
            return {"answered": False, "error": "No answer - " + reason}
        result = dict((reply.get("data") or {}).get("result") or {})
        result.update(answered=True, reply=reply.get("text") or "")
        return result

    # One pilot transmission
    def handle_as_pilot(self, text: str, callsign: str | None, freq: str, execute: bool = True,
                        transcript: Transcript | None = None) -> dict:
        """
        Process one pilot transmission end to end (the mirror of handle()): the controller engine
        answers over the radio bus; here the clearance is flown (execute) and everything logged.

        callsign: the aircraft you speak for (None = not recognised)
        freq: the frequency you call on
        transcript: the STT result if the transmission came from voice (for logging)

        Returns: dict - role ("pilot"), callsign, transmission, freq, answered (False = nobody answered),
                        reply, tts_text, intent, commands, executed (stack commands sent), error
        """
        result = {"time": datetime.now().isoformat(timespec="seconds"), "role": "pilot",
                  "callsign": callsign, "transmission": text, "freq": freq, "answered": False,
                  "reply": "", "tts_text": "", "intent": None, "commands": [], "executed": [], "error": None}
        if transcript is not None:
            result["stt"] = transcript.to_dict()

        result.update(self._ask_controller_engine(text, callsign, freq))
        result["callsign"] = callsign       # the aircraft you speak for (not the controller's guess)

        if execute and callsign and result.get("commands"):
            result["executed"] = self.bluesky.execute(callsign, result["commands"])
        self._log(result)
        return result

    @staticmethod
    def _log(result: dict):
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(result, ensure_ascii=False) + "\n")
