"""
The AI controller ("Budapest Control") of the Budapest sectors (data/sectors.json, role "own").

ControllerEngine.respond(): a pilot's transmission -> the caller's state, the sector it is in,
nearby traffic, the recent exchange with it -> LLM controller (controller_prompts.py) ->
reply + intent + the commands of the instruction (for the aircraft's autopilot).

On the bus (ControllerStation) the engine listens to the frequencies of its sectors (and, with
CONTROLLER_SERVES_NEIGHBOURS, of the neighbour ACCs). For each pilot transmission it answers with
a "transmission" (spoken), or - when a controller would stay silent (correct readback) or something
failed - a "result" (not spoken); both carry data["result"]. It owns the aircraft it identified
and hands them over to the next sector before they cross the border ("contact <unit> <frequency>").
The engine never moves an aircraft itself: like a real controller it can only talk.

Run:  python -m engines.controller                 (all Budapest sectors)
      python -m engines.controller --sectors WEST  (one sector - e.g. one process per computer)
"""

import argparse
import queue
import socket
import sys
import threading
import time
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import sectors as S  # noqa: E402
from bluesky_connector import BlueSkyConnector  # noqa: E402
from callsign_resolver import compact, resolve_callsign  # noqa: E402
from geo import compass, distance_bearing  # noqa: E402
from llm_engine import LLMEngine  # noqa: E402
from llm_roles import ControllerRole  # noqa: E402
from phraseology import spoken_callsign, spoken_frequency, to_speech  # noqa: E402
from radio.protocol import new_message  # noqa: E402

HISTORY_LINES = 8

class ControllerEngine:
    def __init__(self, sector_names: list[str] | None = None, bluesky: BlueSkyConnector | None = None,
                 llm: LLMEngine | None = None):
        self.sectors = [s for s in S.own_sectors() if not sector_names or s["name"] in sector_names]
        if not self.sectors:
            raise ValueError(f"No own sector matches {sector_names} (data/sectors.json)")
        # The neighbour ACCs (Wien Radar, …): answered too, so a handover out of Hungary gets an answer
        serve = config.CONTROLLER_SERVES_NEIGHBOURS and not sector_names
        self.neighbours = [s for s in S.all_sectors() if s.get("role", "own") != "own"] if serve else []
        self.bluesky = bluesky or BlueSkyConnector(config.ZMQ_HOST, config.BS_HOST, config.BS_PORT)
        # The shared LLM engine (llm_engine.py) playing the controller role (llm_roles.py)
        self.role = ControllerRole()
        self.llm = llm or LLMEngine(api_key=config.GROQ_API_KEY,
                                    model=config.CONTROLLER_LLM_MODEL,
                                    role=self.role)
        self.history: dict[str, deque] = defaultdict(lambda: deque(maxlen=HISTORY_LINES))
        self._history_lock = threading.Lock()

    @property
    def frequencies(self) -> list[str]:
        return [s["frequency"] for s in self.sectors + self.neighbours]

    def remember(self, callsign: str, who: str, text: str):
        """Adds a line to the exchange with this aircraft (the LLM sees the last few)."""
        with self._history_lock:
            self.history[callsign].append((who, text))

    # Context for the LLM
    def _traffic(self, me: dict, everyone: list[dict]) -> list[str]:
        nm, ft = config.CONTROLLER_TRAFFIC_NM, config.CONTROLLER_TRAFFIC_FT
        out = []
        for a in everyone:
            if a["callsign"] == me["callsign"] or abs(a["alt_ft"] - me["alt_ft"]) > ft:
                continue
            dist, brg = distance_bearing(a["lat"], a["lon"], ref=(me["lat"], me["lon"]))
            if dist <= nm:
                out.append((dist, f"{a['callsign']} FL{round(a['alt_ft'] / 100):03d}, heading {a['hdg']:03d}°, "
                                  f"{dist:.0f} NM {compass(brg)} of the caller"))
        return [t for _, t in sorted(out)][:6]

    def _identify(self, text: str, station: str | None, everyone: list[dict]) -> str | None:
        """The caller: the transmitting station, or the callsign heard in the text."""
        ids = {a["callsign"] for a in everyone}
        if station and station.upper() in ids:
            return station.upper()
        return resolve_callsign(text, list(ids)).callsign

    # One pilot transmission 
    def respond(self, text: str, freq: str, station: str | None = None) -> dict:
        """
        Returns: dict - reply (what the controller says, may be empty), tts_text, intent, commands,
                        handover, callsign, sector (worked), in_sector (where the aircraft is),
                        latency_ms, warnings, error, raw
        """
        t0 = time.perf_counter()
        sector = S.by_frequency(freq) or self.sectors[0]
        r = {"reply": "", "tts_text": "", "intent": None, "commands": [], "handover": None, "callsign": None,
             "sector": sector["name"], "in_sector": None, "latency_ms": 0, "warnings": [], "error": None, "raw": ""}
        everyone = self.bluesky.list_aircraft()
        if everyone is None:
            r["error"] = "The simulator is unreachable (is the state_reader plugin running?)."
            return r
        callsign = self._identify(text, station, everyone)
        if not callsign:
            r.update(reply=f"Station calling {sector['callsign']}, say again your callsign.", intent="say_again")
            r["tts_text"] = to_speech(r["reply"])
            return r
        me = next(a for a in everyone if a["callsign"] == callsign)
        in_sector = S.sector_at(me["lat"], me["lon"])
        r.update(callsign=callsign, in_sector=in_sector["name"] if in_sector else None)

        ctx = {"sector": sector, "others": [s for s in S.all_sectors() if s["name"] != sector["name"]],
               "aircraft": me, "spoken": spoken_callsign(callsign), "in_sector": in_sector,
               "traffic": self._traffic(me, everyone), "history": self._history(callsign),
               "traffic_nm": config.CONTROLLER_TRAFFIC_NM, "traffic_ft": config.CONTROLLER_TRAFFIC_FT}
        # The shared engine: prompt -> model -> JSON -> intent / commands checked -> speakable reply
        resp = self.llm.run(ctx, text, role=self.role)
        r.update(raw=resp.raw, reply=resp.reply, tts_text=resp.tts_text, intent=resp.intent,
                 commands=resp.commands, handover=resp.handover)
        r["warnings"].extend(resp.warnings)
        r["latency_ms"] = int((time.perf_counter() - t0) * 1000)
        if resp.error:
            r["error"] = f"Controller LLM error: {resp.error}"
            return r

        self.remember(callsign, "PILOT", text)
        if r["reply"]:
            self.remember(callsign, "ATC", r["reply"])
        return r

    def _history(self, callsign: str) -> list:
        with self._history_lock:
            return list(self.history[callsign])


# On the radio bus
class ControllerStation:
    """
    The controller engine on the bus.
      - Answers pilots on its frequencies (handle): check-in, requests, readbacks, radio check.
      - Owns every aircraft it identified in one of its own sectors, and watches the radar for
        them (radar_loop): HANDOVER_LEAD_S before an aircraft leaves the sector it says
        "<callsign>, contact <next unit> <frequency>"; the pilot then checks in with that unit.
    """

    def __init__(self, engine: ControllerEngine, radio):
        self.engine, self.radio = engine, radio
        self.owned: dict[str, dict] = {} # callsign -> {"sector": name, "handed_over": time | None}
        self.lock = threading.Lock()

    def status(self) -> dict:
        """For the heartbeat: the aircraft this engine controls and their handover state."""
        with self.lock:
            return {cs: {"sector": o["sector"], "handed_over": o["handed_over"] is not None}
                    for cs, o in self.owned.items()}

    # A pilot spoke
    def handle(self, msg: dict):
        if msg["type"] != "transmission" or msg["from"]["role"] != "pilot":
            return
        if self._handover_readback(msg):
            return
        r = self.engine.respond(msg["text"] or "", msg["freq"], station=msg["from"]["station"])
        sector = S.by_frequency(msg["freq"]) or self.engine.sectors[0]
        if r["reply"]:
            self.radio.transmit(msg["freq"], r["reply"], to=r["callsign"] or msg["from"]["station"],
                                in_reply_to=msg["id"], data={"result": r, "callsign": r["callsign"]},
                                role="controller", station=sector["callsign"])
        else:
            self.radio.publish(new_message("result", "controller_engine", self.radio.station, freq=msg["freq"],
                                           in_reply_to=msg["id"], data={"result": r}))
        # Identified in one of our own sectors -> from now on this controller is responsible for it
        if r["intent"] == "identified" and r["callsign"] and r["in_sector"] == sector["name"] \
                and sector.get("role", "own") == "own":
            with self.lock:
                self.owned[r["callsign"]] = {"sector": sector["name"], "handed_over": None}
        print(f"[{datetime.now():%H:%M:%S}] {msg['freq']} {msg['from']['station']}: {msg['text']}\n"
              f"{'':11}→ {sector['callsign']}: {r['reply'] or '(no reply)'}  [{r['intent']}] "
              f"{r['commands'] or ''} {r['error'] or ''} ({r['latency_ms']} ms)", flush=True)

    def _handover_readback(self, msg: dict) -> bool:
        """
        The readback of our handover ("one two zero decimal three eight zero, <callsign>") is checked
        directly – the frequency's digits must be in it: correct -> silence, wrong -> "negative, contact …".
        Returns True if the transmission was such a readback (handled here, no LLM needed).
        """
        cs = msg["from"]["station"]
        with self.lock:
            o = dict(self.owned.get(cs) or {})
        sector = S.by_name(o.get("sector"))
        if not o.get("handover") or not sector or msg["freq"] != sector["frequency"]:
            return False
        ho = o["handover"]
        heard = "".join(ch for ch in compact(msg["text"] or "") if ch.isdigit())
        correct = ho["frequency"].replace(".", "") in heard
        self.engine.remember(cs, "PILOT", msg["text"] or "")
        if correct:
            result = {"reply": "", "intent": "readback_correct", "callsign": cs, "commands": [], "error": None}
            self.radio.publish(new_message("result", "controller_engine", self.radio.station, freq=msg["freq"],
                                           in_reply_to=msg["id"], data={"result": result}))
            print(f"[{datetime.now():%H:%M:%S}] {msg['freq']} {cs}: {msg['text']}\n{'':11}→ (readback correct)",
                  flush=True)
            return True
        text = f"{spoken_callsign(cs)}, negative, contact {ho['callsign']} {spoken_frequency(ho['frequency'])}"
        self.engine.remember(cs, "ATC", text)
        result = {"reply": text, "tts_text": to_speech(text), "intent": "handover", "callsign": cs,
                  "commands": [], "handover": ho, "error": None}
        self.radio.transmit(msg["freq"], text, to=cs, in_reply_to=msg["id"], role="controller",
                            station=sector["callsign"],
                            data={"callsign": cs, "intent": "handover", "handover": ho, "result": result})
        print(f"[{datetime.now():%H:%M:%S}] {msg['freq']} {cs}: {msg['text']}\n{'':11}→ {text}  (readback wrong)",
              flush=True)
        return True

    # Radar: handovers
    def radar_loop(self):
        while True:
            try:
                self._radar_tick()
            except Exception as e:      # the radar must keep running
                print(f"[Controller engine] radar error: {e}", flush=True)
            time.sleep(config.RADAR_INTERVAL_S)

    def _radar_tick(self):
        with self.lock:
            owned = dict(self.owned)
        if not owned:
            return
        traffic = {a["callsign"]: a for a in self.engine.bluesky.list_aircraft() or []}
        for cs, o in owned.items():
            a = traffic.get(cs)
            here = S.sector_at(a["lat"], a["lon"]) if a else None
            if a is None or (o["handed_over"] and (here or {}).get("name") != o["sector"]):
                with self.lock:                        # gone, or handed over and left: no longer ours
                    self.owned.pop(cs, None)
                continue
            if o["handed_over"]:
                continue
            if here is not None and here["name"] != o["sector"]:
                self.hand_over(cs, o, here, 0)         # already in the next sector: hand over now
                continue
            t_exit, nxt = S.predict_exit(a)
            if t_exit is not None and nxt is not None and t_exit <= config.HANDOVER_LEAD_S:
                self.hand_over(cs, o, nxt, t_exit)

    def hand_over(self, callsign: str, o: dict, nxt: dict, t_exit: int):
        """'<callsign>, contact <unit> <frequency>' on the frequency of the sector that owns it."""
        sector = S.by_name(o["sector"])
        text = f"{spoken_callsign(callsign)}, contact {nxt['callsign']} {spoken_frequency(nxt['frequency'])}"
        handover = {"sector": nxt["name"], "frequency": nxt["frequency"], "callsign": nxt["callsign"]}
        result = {"reply": text, "tts_text": to_speech(text), "intent": "handover", "commands": [],
                  "handover": handover, "callsign": callsign, "sector": sector["name"], "seconds_to_border": t_exit}
        with self.lock:
            o["handed_over"] = time.time()
            if callsign in self.owned:
                self.owned[callsign].update(handed_over=o["handed_over"], handover=handover)
        self.engine.remember(callsign, "ATC", text)    # so the pilot's readback can be checked
        self.radio.transmit(sector["frequency"], text, to=callsign, role="controller", station=sector["callsign"],
                            data={"callsign": callsign, "intent": "handover", "handover": handover, "result": result})
        print(f"[{datetime.now():%H:%M:%S}] {sector['frequency']} {sector['callsign']}: {text}  "
              f"(border in {t_exit} s)", flush=True)


def run(sector_names: list[str] | None = None):
    from radio.client import RadioClient
    engine = ControllerEngine(sector_names)
    names = ",".join(s["name"] for s in engine.sectors)
    station = f"controller-engine-{names}@{socket.gethostname()}"
    radio = RadioClient(role="controller_engine", station=station, frequencies=engine.frequencies, use_inbox=True)
    controllers = ControllerStation(engine, radio)
    radio.start_heartbeat(lambda: {"sectors": [s["name"] for s in engine.sectors],
                                   "neighbours": [s["name"] for s in engine.neighbours],
                                   "frequencies": engine.frequencies, "model": engine.llm.model,
                                   "owned": controllers.status()})
    threading.Thread(target=controllers.radar_loop, daemon=True, name="controller-radar").start()
    print(f"[Controller engine] {station} – sectors {names} "
          f"(+ answers as {', '.join(s['name'] for s in engine.neighbours) or 'no neighbour'}) "
          f"on {', '.join(engine.frequencies)} (bus {config.BUS_HOST}), LLM {engine.llm.model}", flush=True)
    while True:
        try:
            msg = radio.inbox.get(timeout=1)
        except queue.Empty:
            continue
        try:
            controllers.handle(msg)
        except Exception as e:      # one bad message must not stop the engine
            print(f"[Controller engine] error: {e}", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Controller engine (LLM controller on the radio bus)")
    p.add_argument("--sectors", nargs="*", help="sector names (default: every own sector)")
    a = p.parse_args()
    try:
        run(a.sectors)
    except KeyboardInterrupt:
        pass
