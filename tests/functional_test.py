"""
Automated functional test of the Pseudo-pilot logic (Chapter 5).

The test cases of tests/functional_cases.csv are given as TEXT to the pilot logic - PilotEngine.answer,
the same code the pilot engine runs - without speech recognition and speech synthesis. Every case is
repeated N times, and before every run the test aircraft (config.DEMO_AIRCRAFT[0], DLH12C) is reset to
its starting state with BlueSky's MOVE command, so the cases do not depend on each other.

For each run three things are checked against the expected result of the case:
  status    the pilot's decision (ACCEPT, UNABLE, SAY_AGAIN, ACKNOWLEDGE, or NO REPLY)
  commands  the commands sent to the simulator (as a set, e.g. {ALT 36000, HDG 120}), all executed
  readback  the readback contains every "readback_must" item and none of the "readback_not" items
            (compared in the compact form of the callsign resolver: "three six zero" -> "360")

Needs: BlueSky running with the two plugins (start_app.bat starts it) and the Groq API key.
The pilot engine and the user interface do not have to run.

    python tests/functional_test.py: every case, 3 repeats
    python tests/functional_test.py --repeats 5
    python tests/functional_test.py --cases 2,4,24: only these cases
    python tests/functional_test.py --no-reset: keep the state between cases (as in the manual test)

Output: results/functional_<date>_<time>.csv (one row per run) and a summary on the console.
"""
import argparse
import csv
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config # noqa: E402
from callsign_resolver import compact # noqa: E402
from engines.pilot import PilotEngine # noqa: E402
from generate_live_scenario import tas_to_cas_kts # noqa: E402

CASES = ROOT / "tests" / "functional_cases.csv"
RESULTS = ROOT / "results"
RESET_TIMEOUT_S = 5.0 # how long to wait for BlueSky to apply the reset
RESULT_FIELDS = ["run_time", "case", "group", "repeat", "instruction", "intentional_error",
                 "expected_status", "actual_status", "status_ok",
                 "expected_commands", "actual_commands", "executed", "commands_ok",
                 "readback", "readback_ok", "passed", "llm_ms", "total_ms", "warnings", "error"]


# Test cases
def load_cases(only: set[str] | None) -> list[dict]:
    with open(CASES, encoding="utf-8", newline="") as f:
        cases = [c for c in csv.DictReader(f) if not only or c["id"] in only]
    if not cases:
        sys.exit(f"No test cases selected from {CASES}")
    return cases


def parse_commands(text: str) -> set[tuple[str, str]]:
    """'HDG 90; ALT 38000' -> {('HDG', '90'), ('ALT', '38000')}"""
    out = set()
    for part in (text or "").split(";"):
        if part.strip():
            ctype, value = part.split()
            out.add((ctype.upper(), value))
    return out


def items(text: str) -> list[str]:
    """'360 | Lufthansa one two charlie' -> ['360', 'lufthansa12c'] (compact forms)."""
    return [compact(x) for x in (text or "").split("|") if x.strip()]


# The test aircraft
class TestAircraft:
    """Resets the demo aircraft to its starting state (position, level, heading, speed) with MOVE."""

    def __init__(self, bluesky):
        self.bluesky = bluesky
        self.ac = config.DEMO_AIRCRAFT[0]
        self.cas = tas_to_cas_kts(self.ac["spd_kts"], self.ac["alt_ft"]) # the starting speed as CAS

    @property
    def callsign(self) -> str:
        return self.ac["callsign"]

    def reset(self) -> bool:
        a = self.ac
        cs = a["callsign"]
        self.bluesky.send_command(f"MOVE {cs} {a['lat']} {a['lon']} {a['alt_ft']} {a['hdg']} {self.cas} 0")
        self.bluesky.send_command(f"ALT {cs} {a['alt_ft']}") # the autopilot targets as well
        self.bluesky.send_command(f"HDG {cs} {a['hdg']}")
        self.bluesky.send_command(f"SPD {cs} {self.cas}")
        deadline = time.time() + RESET_TIMEOUT_S
        while time.time() < deadline: # wait until BlueSky has applied it
            s = self.bluesky.get_aircraft_state(cs)
            if s and abs(s["alt_ft"] - a["alt_ft"]) < 100 and abs(((s["hdg"] - a["hdg"] + 180) % 360) - 180) < 2:
                return True
            time.sleep(0.2)
        return False


# One run
def run_case(engine: PilotEngine, case: dict) -> dict:
    error_type = case["intentional_error"] or None
    t0 = time.perf_counter()
    r = engine.answer(case["instruction"], execute=True, callsign=None,
                      intentional_error={"next": error_type} if error_type else None)
    total_ms = int((time.perf_counter() - t0) * 1000)

    out = r.get("output") or {}
    readback = out.get("readback") or ""
    replied = bool(r.get("callsign")) and bool(readback)
    status = out.get("status") if replied else "NO REPLY"
    commands = {(c["type"], str(c["value"])) for c in out.get("commands") or []}
    expected_commands = parse_commands(case["expected_commands"])

    status_ok = status == case["expected_status"]
    # every command BlueSky executes was sent (a frequency change is not a simulator command: the pilot retunes)
    to_execute = [c for c in out.get("commands") or [] if c["type"] != "FREQ"]
    commands_ok = commands == expected_commands and len(r.get("executed") or []) == len(to_execute)
    text = compact(readback)
    readback_ok = (all(x in text for x in items(case["readback_must"]))
                   and not any(x in text for x in items(case["readback_not"])))
    if case["expected_status"] == "NO REPLY":
        readback_ok = not readback

    response = r.get("response") or {}
    return {"case": case["id"], "group": case["group"], "instruction": case["instruction"],
            "intentional_error": error_type or "",
            "expected_status": case["expected_status"], "actual_status": status, "status_ok": status_ok,
            "expected_commands": case["expected_commands"],
            "actual_commands": "; ".join(f"{t} {v}" for t, v in sorted(commands)),
            "executed": "; ".join(r.get("executed") or []), "commands_ok": commands_ok,
            "readback": readback, "readback_ok": readback_ok,
            "passed": status_ok and commands_ok and readback_ok,
            "llm_ms": response.get("latency_ms", ""), "total_ms": total_ms,
            "warnings": "; ".join(response.get("warnings") or []), "error": r.get("error") or ""}


# Summary
def summary(rows: list[dict], repeats: int):
    def share(key, subset=rows):
        return f"{sum(r[key] for r in subset)}/{len(subset)} ({100 * sum(r[key] for r in subset) / len(subset):.0f}%)"

    print("\nCase  Passed  Statuses seen")
    by_case: dict[str, list[dict]] = {}
    for r in rows:
        by_case.setdefault(r["case"], []).append(r)
    consistent = 0
    for case, runs in by_case.items():
        statuses = sorted({r["actual_status"] for r in runs})
        consistent += len(statuses) == 1
        mark = "" if all(r["passed"] for r in runs) else "  <-- " + runs[0]["expected_status"] + " expected"
        print(f"{case:>4}  {sum(r['passed'] for r in runs)}/{len(runs)}     {', '.join(statuses)}{mark}")

    llm = [r["llm_ms"] for r in rows if isinstance(r["llm_ms"], int) and r["llm_ms"] > 0]
    print(f"\nRuns: {len(rows)} ({len(by_case)} cases x {repeats})")
    print(f"Passed:   {share('passed')}")
    print(f"Status:   {share('status_ok')}")
    print(f"Commands: {share('commands_ok')}")
    print(f"Readback: {share('readback_ok')}")
    print(f"Same status in every repeat: {consistent}/{len(by_case)} cases")
    if llm:
        print(f"Language model time: median {statistics.median(llm):.0f} ms, max {max(llm)} ms")


def main():
    parser = argparse.ArgumentParser(description="Automated functional test of the pilot logic")
    parser.add_argument("--repeats", type=int, default=3, help="runs per case (default 3)")
    parser.add_argument("--cases", help="only these case ids, e.g. 2,4,24")
    parser.add_argument("--no-reset", action="store_true", help="do not reset the aircraft before each run")
    parser.add_argument("--pause", type=float, default=1.0, help="seconds between runs (API rate limits)")
    args = parser.parse_args()

    cases = load_cases(set(args.cases.split(",")) if args.cases else None)
    engine = PilotEngine()
    aircraft = TestAircraft(engine.bluesky)
    if engine.bluesky.get_aircraft_state(aircraft.callsign) is None:
        sys.exit(f"{aircraft.callsign} is not in the simulation - is BlueSky running with the demo aircraft?")

    RESULTS.mkdir(exist_ok=True)
    out_path = RESULTS / f"functional_{datetime.now():%Y%m%d_%H%M%S}.csv"
    rows = []
    print(f"{len(cases)} cases x {args.repeats} repeats, model {engine.llm.model} -> {out_path.name}")
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=RESULT_FIELDS)
        writer.writeheader()
        for repeat in range(1, args.repeats + 1):
            for case in cases:
                if not args.no_reset and not aircraft.reset():
                    print(f"  ! case {case['id']}: the reset of {aircraft.callsign} was not confirmed")
                row = {"run_time": datetime.now().isoformat(timespec="seconds"), "repeat": repeat,
                       **run_case(engine, case)}
                writer.writerow(row)
                f.flush()
                rows.append(row)
                print(f"  [{repeat}] case {case['id']:>2} {'OK  ' if row['passed'] else 'FAIL'} "
                      f"{row['actual_status']:<11} {row['readback'][:70]}")
                time.sleep(args.pause)
    if not args.no_reset:
        aircraft.reset() # leave the aircraft as it was at the start
    summary(rows, args.repeats)
    print(f"\nDetails: {out_path}")


if __name__ == "__main__":
    main()
