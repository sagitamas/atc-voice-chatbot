"""
The LLM pilots of all aircraft in the simulation.
"""
import queue
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config # noqa: E402
import sectors as S # noqa: E402
from bluesky_connector import BlueSkyConnector # noqa: E402
from callsign_resolver import resolve_callsign # noqa: E402
from llm_engine import LLMEngine # noqa: E402
from phraseology import spoken_callsign, spoken_level # noqa: E402
from radio.protocol import new_message # noqa: E402
import intentional_errors # noqa: E402
from aircraft_limits import limits_for # noqa: E402


class PilotEngine:
    def __init__(self, bluesky: BlueSkyConnector | None = None, llm: LLMEngine | None = None):
        self.bluesky = bluesky or BlueSkyConnector(config.ZMQ_HOST, config.BS_HOST, config.BS_PORT)
        self.llm = llm or LLMEngine(api_key=config.GROQ_API_KEY, model=config.LLM_MODEL)
        self.last_error: dict[str, bool] = {} # callsign and its last reply had an intentional error or not

    def answer(self, instruction: str, execute: bool = True, callsign: str | None = None, intentional_error: dict | None = None) -> dict:
        """
        One controller instruction, answered by the addressed aircraft's pilot.
        """
        result = {"callsign": None, "state": None, "response": None, "output": None, "executed": [], "error": None,
             "callsign_source": "resolver" if callsign is None else "given"}

        if callsign is None:
            callsign = self._resolve(instruction, result)
            if callsign is None:
                return result
        callsign = callsign.upper().strip()
        result["callsign"] = callsign

        state = self.bluesky.get_aircraft_state(callsign)
        if not state:
            result["error"] = f"{callsign} was not found in the simulation (or state_reader is not running)."
            return result
        result["state"] = state

        resp = self.llm.run(state, instruction)
        result["output"] = resp.output() # JSON: readback, tts_text, status, commands
        result["response"] = resp.to_dict() # details (raw output, latency, warnings)
        if resp.error:
            result["error"] = resp.error
        self._deliberate(result, callsign, intentional_error)
        out = result["output"]
        if execute and out["status"] == "ACCEPT" and out["commands"]:
            result["executed"] = self.bluesky.execute(callsign, out["commands"])
        return result
    
    def _deliberate(self, result: dict, callsign: str, settings: dict | None):
        """Applies a intentional pilot error to the validated answer, if one is due."""
        if result.get("error"):
            return # never on top of a real failure
        limits = limits_for((result.get("state") or {}).get("type")) # wrong values stay within the type's limits
        choice = intentional_errors.decide(settings, callsign, result["output"], self.last_error.get(callsign, False),
                                           limits=limits)
        self.last_error[callsign] = choice is not None
        if choice is None:
            return
        etype, mode, new = choice
        result["intentional_error"] = {"type": etype, "mode": mode, "original": result["output"]}
        result["output"] = new
        result["response"].update(readback=new["readback"], tts_text=new["tts_text"], commands=new["commands"])

    def _resolve(self, instruction: str, r: dict) -> str | None:
        """The callsign resolver step (fills callsign_match / error into r)."""
        aircraft = self.bluesky.list_aircraft()
        if aircraft is None:
            r["error"] = "The simulator is unreachable (is the state_reader plugin running?)."
            return None
        match = resolve_callsign(instruction, [a["callsign"] for a in aircraft])
        r["callsign_match"] = match.to_dict()
        if not match.callsign:
            r["error"] = match.error
            return None
        return match.callsign


# On the radio bus 
HUMAN_HOLD_S = 600 # an aircraft a human spoke for stays human-flown this long
CHECKIN_RETRY_S = 30 # a check-in nobody answered is repeated after this long
# Controller transmissions the pilot does not answer: acknowledgements of what the pilot said
NO_ANSWER_INTENTS = {"identified", "readback_correct", "acknowledge", "radio_check", "unable"}


class PilotStation:
    """
    The pilot engine on the bus.
      - Answers controllers (handle_controller): readback + flies the instruction.
      - Flies the radio of the AI traffic (the aircraft selected on the UI's "AI traffic" page,
        heartbeat data "ai_tracked"): each has a tuned frequency; it only listens there, reads back
        a frequency change ("contact …", FREQ command), tunes, and checks in with the new unit when
        it enters that unit's sector (radar_loop).
    """

    def __init__(self, engine: PilotEngine, radio):
        self.engine, self.radio = engine, radio
        self.human_seen: dict[str, float] = {} # callsign -> time a human pilot last spoke for it
        self.radios: dict[str, dict] = {} # AI traffic: callsign -> radio state
        self.lock = threading.Lock()

    # Who flies what
    def human_flown(self) -> set[str]:
        """Aircraft a human is flying: announced in the UI's heartbeat, or a human pilot spoke for them."""
        now = time.time()
        announced = {s["data"].get("human_pilot_of") for s in self.radio.online("ui") if s["data"].get("human_pilot_of")}
        return announced | {cs for cs, t in self.human_seen.items() if now - t < HUMAN_HOLD_S}

    def ai_tracked(self) -> set[str]:
        """The AI traffic selected on the UI's "AI traffic" page (minus human-flown aircraft)."""
        tracked = {cs for s in self.radio.online("ui") for cs in (s["data"].get("ai_tracked") or [])}
        return tracked - self.human_flown()

    def status(self) -> dict:
        """For the heartbeat: the radio state of every AI-flown aircraft."""
        with self.lock:
            return {cs: {k: st[k] for k in ("freq", "unit", "checked_in", "checkin_due")}
                    for cs, st in self.radios.items()}

    # A transmission was heard
    def handle(self, msg: dict):
        if msg["type"] != "transmission":
            return
        if msg["from"]["role"] == "pilot" and (msg.get("data") or {}).get("human"):
            self.human_seen[msg["from"]["station"]] = time.time() # a human flies this aircraft
        elif msg["from"]["role"] == "controller":
            self.handle_controller(msg)

    def handle_controller(self, msg: dict):
        """A controller spoke: the addressed aircraft answers (or a not-spoken result is published)."""
        d = msg.get("data") or {}
        callsign = d.get("callsign")
        intent = (d.get("result") or {}).get("intent") or d.get("intent")
        if callsign and callsign in self.human_flown():
            return # a human flies it – the human answers
        st = self.radios.get(callsign) if callsign else None
        if st is not None and msg["freq"] not in (st["freq"], config.PRACTICE_FREQUENCY):
            return # an AI aircraft only hears its tuned frequency
        if intent in NO_ANSWER_INTENTS:
            if st is not None and intent == "identified":
                with self.lock:
                    st.update(checked_in=True, checkin_due=False)
            return
        if st is not None and intent == "say_again" and st["checkin_due"]:
            st["last_call"] = 0 # the check-in was not understood: call again
            return
        self._answer(msg, d, callsign)

    def _answer(self, msg: dict, data: dict, callsign: str | None):
        t0 = time.perf_counter()
        result = self.engine.answer(msg["text"] or "", execute=data.get("execute", True), callsign=callsign, intentional_error=data.get("intentional_error"))
        result["engine_ms"] = int((time.perf_counter() - t0) * 1000)
        out = result.get("output") or {}
        if result["callsign"] and result["callsign"] in self.human_flown():
            return
        if out.get("readback"):
            self.radio.transmit(msg["freq"], out["readback"], to=msg["from"]["station"], in_reply_to=msg["id"],
                                data={"result": result, "callsign": result["callsign"]}, role="pilot", station=result["callsign"])
        else:
            self.radio.publish(new_message("result", "pilot_engine", self.radio.station, freq=msg["freq"],
                                           in_reply_to=msg["id"], data={"result": result}))
        freq = next((c["value"] for c in out.get("commands") or [] if c["type"] == "FREQ"), None)
        if freq and out.get("status") == "ACCEPT" and result["callsign"] in self.radios:
            self.tune(result["callsign"], freq)
        error_tag = f" [intentional {result['intentional_error']['type']}]" if result.get("intentional_error") else ""
        print(f"[{datetime.now():%H:%M:%S}] {msg['freq']} ATC: {msg['text']}\n"
              f"{'':11}→ {result['callsign'] or 'nobody'}: {out.get('readback') or result.get('error')}  "
              f"{result['executed'] or ''} ({result['engine_ms']} ms){error_tag}", flush=True)

    def tune(self, callsign: str, freq: str):
        """Frequency change: tune, and check in with the new unit once in its sector."""
        unit = (S.by_frequency(freq) or {}).get("callsign", "Control")
        with self.lock:
            self.radios[callsign].update(freq=freq, unit=unit, checked_in=False, checkin_due=True, last_call=0)
        print(f"[{datetime.now():%H:%M:%S}] {callsign} tuned to {freq} ({unit})", flush=True)

    # Radar: initial call and check-ins of the AI traffic
    def radar_loop(self):
        while True:
            try:
                self._radar_tick()
            except Exception as e: # the radar must keep running
                print(f"[Pilot engine] radar error: {e}", flush=True)
            time.sleep(config.RADAR_INTERVAL_S)

    def _radar_tick(self):
        tracked = self.ai_tracked()
        with self.lock:
            for cs in [cs for cs in self.radios if cs not in tracked]:
                del self.radios[cs] # no longer AI traffic
        if not tracked:
            return
        traffic = {a["callsign"]: a for a in self.engine.bluesky.list_aircraft() or []}
        for cs in tracked:
            a = traffic.get(cs)
            here = S.sector_at(a["lat"], a["lon"]) if a else None
            if a is None or (cs not in self.radios and here is None):
                continue
            with self.lock:
                # newly selected: tuned to the sector it is in, first call due
                st = self.radios.setdefault(cs, {"freq": here["frequency"], "unit": here["callsign"],
                                                 "checked_in": False, "checkin_due": True, "last_call": 0})
            due = (st["checkin_due"] and here is not None and here["frequency"] == st["freq"]
                   and time.time() - st["last_call"] > CHECKIN_RETRY_S)
            if due:
                self.check_in(cs, a, st)

    def check_in(self, callsign: str, a: dict, st: dict):
        """The initial call on a frequency: '<unit>, <callsign>, flight level …' (+ the cleared level if changing)."""
        text = f"{st['unit']}, {spoken_callsign(callsign)}, {spoken_level(a['alt_ft'])}"
        target = a.get("sel_alt_ft")
        if target is not None and abs(target - a["alt_ft"]) > 300:
            text += f", {'climbing' if target > a['alt_ft'] else 'descending'} {spoken_level(target)}"
        st["last_call"] = time.time()
        self.radio.transmit(st["freq"], text, to=st["unit"], role="pilot", station=callsign,
                            data={"callsign": callsign, "intent": "check_in", "ai": True})
        print(f"[{datetime.now():%H:%M:%S}] {st['freq']} {callsign} checks in: {text}", flush=True)


def run():
    from radio.client import RadioClient
    engine = PilotEngine()
    station = f"pilot-engine@{socket.gethostname()}"
    radio = RadioClient(role="pilot_engine", station=station, listen_all=True, use_inbox=True)
    pilots = PilotStation(engine, radio)
    radio.start_heartbeat(lambda: {"model": engine.llm.model, "ai_radios": pilots.status()})
    threading.Thread(target=pilots.radar_loop, daemon=True, name="pilot-radar").start()
    print(f"[Pilot engine] {station} - listening on every frequency (bus {config.BUS_HOST}), "
          f"LLM {engine.llm.model}", flush=True)
    while True:
        try:
            msg = radio.inbox.get(timeout=1)
        except queue.Empty:
            continue
        try:
            pilots.handle(msg)
        except Exception as e: # one bad message must not stop the engine
            print(f"[Pilot engine] error: {e}", flush=True)


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        pass
