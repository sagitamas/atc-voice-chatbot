"""
Server-side state shared by all pages. This is a single-user local app, so one Session
holds the pipeline, the log, the last recording, the selected aircraft and a short-lived
cache of the traffic list (several pages poll it, BlueSky is asked at most once a second).
"""

import queue
import threading
import time
from datetime import datetime

import config
from bluesky_connector import BlueSkyConnector
from main import ATCVoiceChatbot
from voices import voice_for

MAX_LOG_LINES = 500
MAX_RADIO_LOG = 100
TRAFFIC_CACHE_S = 1.0
MAX_RECENT = 7


class Session:
    def __init__(self):
        self.app = ATCVoiceChatbot()
        self.lock = threading.Lock() # one instruction at a time
        self.transcribing = False # True while a recording is being transcribed
        self.log_lines: list[str] = []
        self.selected: str | None = None # aircraft selected on the Traffic page
        self.speaking = False # True while the pilot's readback is played (push-to-talk)
        self.radio_log: list[dict] = [] # push-to-talk exchanges, newest first
        self.pttc_log: list[dict] = [] # Push-to-talk controller exchanges (you = pilot), newest first
        self.flying: str | None = None # the aircraft you fly on the Push-to-talk controller page
        self.ai_tracked: set[str] = set() # AI traffic ("AI traffic" page): flown by the AI engines
        self.ai_listen = False # read the AI traffic's radio aloud
        self.sim_speed = 1.0 # BlueSky DTMULT set from the UI
        self._speech_q: queue.Queue = queue.Queue()
        self.on_exit = None # set by ui.app.run(): called by the Quit button
        # Separate connector with a short timeout for polling, so pages don't hang when BlueSky is down
        self._poll = BlueSkyConnector(config.ZMQ_HOST, config.BS_HOST, config.BS_PORT, zmq_timeout_ms=1000)
        self._poll.verbose = False
        self._traffic: list[dict] | None = None
        self._traffic_t = 0.0
        self._traffic_lock = threading.Lock()
        # Push-to-talk: which press is being recorded, and the newest release seen (a release can
        # overtake its press on the network – then the press must not start a recording)
        self._ptt = {"recording_seq": None, "released_seq": 0}
        self._ptt_lock = threading.Lock()
        self._radio_ready = False
        self.recent_selected_aircraft: list[str] = []
        # intentional pilot errors (Instructor page)
        self.next_error: str | None = None # for the next reply it fits, then cleared
        self.next_error_aircraft: str | None = None # None = any aircraft
        self.error_rate = 0.0 # random errors (0..1), stays until changed
        self.error_log: list[dict] = [] # injected errors, newest first

    # Radio bus
    @property
    def radio(self):
        """The UI's station on the radio bus; its heartbeat tells the engines who flies what:
        human_pilot_of = the aircraft you fly, ai_tracked = the AI traffic the engines fly."""
        client = self.app.radio
        if not self._radio_ready:
            self._radio_ready = True
            client.start_heartbeat(lambda: {"human_pilot_of": self.flying, "ai_tracked": sorted(self.ai_tracked)})
            client.on_message(self._on_radio)
            threading.Thread(target=self._speech_worker, daemon=True, name="ai-radio-speech").start()
        return client

    # AI traffic
    def involves_ai(self, msg: dict) -> bool:
        """Is this transmission from / to one of the AI traffic aircraft?"""
        d = msg.get("data") or {}
        return bool(self.ai_tracked & {msg["from"]["station"], msg.get("to"), d.get("callsign")})

    def _on_radio(self, msg: dict):
        """(listener thread) AI traffic transmissions are queued to be read aloud if 'Listen' is on."""
        if self.ai_listen and msg["type"] == "transmission" and msg.get("text") and self.involves_ai(msg):
            voice = voice_for(msg["from"]["role"], msg["from"]["station"], msg.get("freq"))
            self._speech_q.put((msg["text"], voice))

    def _speech_worker(self):
        """Reads the queued AI radio transmissions aloud, one after the other, each in its speaker's voice."""
        from phraseology import to_speech
        while True:
            text, voice = self._speech_q.get()
            if not self.ai_listen:
                continue
            self.speaking = True
            try:
                self.app.tts.speak(to_speech(text), voice)
            finally:
                self.speaking = self._speech_q.qsize() > 0

    def set_sim_speed(self, factor: float) -> bool:
        """BlueSky fast-time: DTMULT <factor> (1 = real time)."""
        ok = self.app.bluesky.send_command(f"DTMULT {factor:g}")
        if ok:
            self.sim_speed = factor
        return ok

    def engines_online(self) -> dict:
        """
        {'pilot': bool, 'controller': bool} from the engines' heartbeats.
        """
        return {"pilot": bool(self.radio.online("pilot_engine")),
                "controller": bool(self.radio.online("controller_engine"))}

    # Push-to-talk (shared by the two Push-to-talk pages) ──
    def busy_reason(self) -> str | None:
        """Why a transmission can't start now (None = it can)."""
        rec = self.app.recorder
        if rec is None:
            return "STT is disabled (config.STT_ENABLED)."
        if self.lock.locked() or self.transcribing:
            return "Still processing the last transmission – wait a moment."
        if self.speaking:
            return "The other side is still speaking – wait for the end of the transmission."
        if rec.recording:
            return "The microphone is already recording (another page)."
        return None

    def ptt_start(self, seq: int) -> str | None:
        """Press: starts recording. Returns None if it started, else why not ('' = nothing to do)."""
        with self._ptt_lock:
            if seq <= self._ptt["released_seq"]:
                return ""                       # its release already arrived: nothing to record
            reason = self.busy_reason()
            if reason:
                return reason
            try:
                self.app.recorder.start()
            except Exception as e:
                self.log(f"[Error] Microphone: {e}")
                return f"Microphone error: {e}"
            self._ptt["recording_seq"] = seq
            return None

    def ptt_stop(self, seq: int) -> tuple[bytes, float] | None:
        """Release: stops the recording of this press -> (wav, seconds); None if it never started."""
        rec = self.app.recorder
        with self._ptt_lock:
            self._ptt["released_seq"] = max(self._ptt["released_seq"], seq)
            if self._ptt["recording_seq"] != seq or rec is None or not rec.recording:
                return None
            self._ptt["recording_seq"] = None
            wav, dur = rec.stop()
        return wav, dur
    
    def transcribe_recording(self, wav: bytes, dur: float, model_key: str):
        """
        Transcribes a recording with the given speech model. The aircraft in the simulation go
        into the Whisper prompt. While it runs, .transcribing is True (new recordings must wait).
        """
        callsigns = [a["callsign"] for a in self.traffic() or []] or None
        self.transcribing = True
        try:
            return self.app.transcribe(wav, dur, callsigns, model_key=model_key)
        finally:
            self.transcribing = False

    def log(self, msg: str):
        self.log_lines.append(f"[{datetime.now():%H:%M:%S}] {msg}")
        del self.log_lines[:-MAX_LOG_LINES]

    def add_exchange(self, entry: dict, log: list | None = None):
        """One exchange (transmission + answer) for a radio log (default: the push-to-talk one)."""
        log = self.radio_log if log is None else log
        log.insert(0, entry)
        del log[MAX_RADIO_LOG:]

    def speak_in_background(self, text: str, voice: str = "default", t0: float | None = None):
        """Plays a transmission in the given voice without blocking the caller; .speaking is True meanwhile.
        t0: end of the trainee's transmission (time.perf_counter()), for the end-to-end time in logs/tts.jsonl."""
        def play():
            try:
                if not self.app.tts.speak(text, voice, t0=t0) and self.app.tts.enabled:
                    self.log(f"[TTS] Readback not played: {self.app.tts.last_error}")
            finally:
                self.speaking = False
        self.speaking = True
        threading.Thread(target=play, daemon=True).start()
        
    def intentional_error_settings(self) -> dict | None:
        """Sent with each trainee transmission; the pilot engine decides and applies (intentional_errors.py)."""
        if not self.next_error and not self.error_rate:
            return None
        return {"next": self.next_error, "aircraft": self.next_error_aircraft, "rate": self.error_rate}

    def record_intentional_error(self, result: dict):
        """A reply came back with a deliberate error: log it for the instructor, clear a forced one."""
        error = result["intentional_error"]
        if error["mode"] == "forced":
            self.next_error = self.next_error_aircraft = None
        self.error_log.insert(0, {"time": datetime.now().strftime("%H:%M:%S"), "callsign": result.get("callsign"),
                                  "type": error["type"], "mode": error["mode"], "instruction": result.get("instruction"),
                                  "original": error["original"].get("readback"),
                                  "erroneous": (result.get("output") or {}).get("readback") or "(no reply)"})
        del self.error_log[MAX_RADIO_LOG:]

    # Traffic
    def traffic(self, max_age_s: float = TRAFFIC_CACHE_S) -> list[dict] | None:
        """All aircraft in the simulation (cached for max_age_s); None if BlueSky is unreachable."""
        with self._traffic_lock:
            if time.time() - self._traffic_t > max_age_s:
                self._traffic = self._poll.list_aircraft()
                self._traffic_t = time.time()
            return self._traffic

    def cached_traffic(self) -> list[dict] | None:
        """The last traffic list without asking BlueSky (for building page layouts quickly)."""
        return self._traffic

    def aircraft(self, callsign: str | None) -> dict | None:
        """One aircraft from the (cached) traffic list."""
        if not callsign:
            return None
        return next((a for a in self.traffic() or [] if a["callsign"] == callsign), None)

    def select(self, callsign: str | None, pan: bool = True) -> bool:
        """Selects an aircraft: remembered for all pages and highlighted on the radar."""
        self.selected = callsign
        if not callsign:
            return False
        self.remember(callsign)
        return self.app.highlight(callsign, pan=pan)
    
    def remember(self, callsign: str | None):
        """Puts the aircraft at the top of the recently selected list"""
        if not callsign:
            return
        if callsign in self.recent_selected_aircraft:
            self.recent_selected_aircraft.remove(callsign)
        self.recent_selected_aircraft.insert(0, callsign)
        del self.recent_selected_aircraft[MAX_RECENT:]


_session: Session | None = None
_session_lock = threading.Lock()


def get_session() -> Session:
    """The one Session of the app, created on first use."""
    global _session
    with _session_lock:
        if _session is None:
            _session = Session()
        return _session
