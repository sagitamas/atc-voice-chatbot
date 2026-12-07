"""
Evaluation of the spoken test (Chapter 5): the trainee spoke the test cases on the Push to talk to pilot page.

Nothing is run here - the script only reads what the system logged during the test:
  tests/spoken_map.csv     which logged transmission belongs to which case (time, case, attempt, use, reference, note)
                             use = yes: counted in the results; stt: only in the speech recognition figures
                             (e.g. a wrong value was spoken, or the aircraft was in the wrong state); reference:
                             the spoken text if it differs from the case's instruction
  tests/functional_cases.csv the expected results (the same as in the automated test)
  logs/interactions.jsonl  transcript, callsign, decision, commands, readback, state, STT / LLM / engine times
  logs/tts.jsonl           speech synthesis time, audio length, end-to-end time (end of speech -> pilot speaks)

For every mapped transmission:
  pilot      the same three checks as the automated test (decision, commands, readback)
  STT        word errors of the transcript against the spoken text (after normalising digits, punctuation,
             letters and the word "to"), and whether the right aircraft was addressed
  times      STT, LLM, engine, synthesis and end-to-end time

    python tests/spoken_eval.py

Output: results/spoken_<date>_<time>.csv (one row per transmission) and a summary on the console.
"""
import csv
import json
import re
import statistics
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from callsign_resolver import compact # noqa: E402
from phraseology import NATO # noqa: E402

MAP = ROOT / "tests" / "spoken_map.csv"
CASES = ROOT / "tests" / "functional_cases.csv"
INTERACTIONS = ROOT / "logs" / "interactions.jsonl"
TTS = ROOT / "logs" / "tts.jsonl"
RESULTS = ROOT / "results"
TEST_CALLSIGN = "DLH12C"
GROUPS = {"Basic instructions": [1, 2, 3, 6, 7, 8, 10, 11, 14, 16, 17],
          "Refusals": [4, 5, 9, 12, 13, 15, 18, 21],
          "Language and callsigns": [19, 20, 22],
          "Intentional pilot errors": [23, 24, 25, 26, 27]}
DIGITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
LETTERS = {k.lower(): v.replace("-", "") for k, v in NATO.items()}
TEENS = {w: str(n) for n, w in enumerate(["ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
                                          "seventeen", "eighteen", "nineteen"], start=10)}
JOINED = {"radiocheck": ["radio", "check"]} # words Whisper writes together
FIELDS = ["time", "case", "attempt", "use", "reference", "transcript", "word_errors", "ref_words",
          "callsign", "callsign_ok", "expected_status", "status", "status_ok", "commands", "executed",
          "commands_ok", "readback", "readback_ok", "passed",
          "stt_ms", "llm_ms", "engine_ms", "synth_ms", "e2e_ms", "audio_s", "note"]


# Reading the inputs
def read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def read_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def find_tts(tts_log: list[dict], entry: dict) -> dict:
    """The synthesis of this answer: the same text, played within 30 s after the interaction was logged."""
    text = (entry.get("output") or {}).get("tts_text")
    if not text:
        return {}
    start = datetime.fromisoformat(entry["time"])
    for t in tts_log:
        played = datetime.fromisoformat(t["time"])
        if t["text"] == text and start <= played <= start + timedelta(seconds=30):
            return t
    return {}


# Speech recognition: word errors
def normalise(text: str) -> list[str]:
    """
    The same words in the same form, however Whisper wrote them:
    '1-2-Charlie, climb to FL 360.' and 'one two charlie climb flight level three six zero' differ only in "to"/"FL".
      - lower case, decimals: '120.380' -> '120 decimal 380'
      - punctuation and hyphens -> spaces; '12C' -> '12 c'
      - digits one by one as words, 'niner' -> 'nine', single letters -> NATO words ('c' -> 'charlie')
      - the word 'to' is dropped (spoken in some transmissions and not in others; not an instruction word)
      - grouped numbers as digits ('twelve' -> 'one two'), 'radiocheck' -> 'radio check'
    """
    text = text.lower().replace("x-ray", "xray")
    text = re.sub(r"(\d)\.(\d)", r"\1 decimal \2", text)
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    text = re.sub(r"(\d)([a-z])", r"\1 \2", text)
    text = re.sub(r"([a-z])(\d)", r"\1 \2", text)
    words = []
    for w in text.split():
        w = TEENS.get(w, w)
        if w in JOINED:
            words += JOINED[w]
        elif w.isdigit():
            words += [DIGITS[int(d)] for d in w]
        elif w == "niner":
            words.append("nine")
        elif len(w) == 1 and w in LETTERS:
            words.append(LETTERS[w])
        elif w != "to":
            words.append(w)
    return words


def word_errors(ref: list[str], hyp: list[str]) -> int:
    """Word-level edit distance (substitutions + deletions + insertions)."""
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i]
        for j, h in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h)))
        prev = cur
    return prev[-1]


# The pilot's answer: the same three checks as the automated test
def parse_commands(text: str) -> set:
    return {tuple(p.split()) for p in (text or "").split(";") if p.strip()}


def must_items(text: str) -> list[str]:
    return [compact(x) for x in (text or "").split("|") if x.strip()]


def check(case: dict, entry: dict) -> dict:
    out = entry.get("output") or {}
    readback = out.get("readback") or ""
    replied = bool(entry.get("callsign")) and bool(readback)
    status = out.get("status") if replied else "NO REPLY"
    commands = {(c["type"], str(c["value"])) for c in out.get("commands") or []} if replied else set()
    to_execute = [c for c in out.get("commands") or [] if c["type"] != "FREQ"] if replied else []
    status_ok = status == case["expected_status"]
    commands_ok = commands == parse_commands(case["expected_commands"]) and len(entry.get("executed") or []) == len(to_execute)
    text = compact(readback)
    readback_ok = (all(x in text for x in must_items(case["readback_must"]))
                   and not any(x in text for x in must_items(case["readback_not"])))
    if case["expected_status"] == "NO REPLY":
        readback_ok = not readback
    return {"expected_status": case["expected_status"], "status": status, "status_ok": status_ok,
            "commands": "; ".join(f"{t} {v}" for t, v in sorted(commands)),
            "executed": "; ".join(entry.get("executed") or []), "commands_ok": commands_ok,
            "readback": readback, "readback_ok": readback_ok,
            "passed": status_ok and commands_ok and readback_ok}


# One mapped transmission
def evaluate(row: dict, case: dict, entry: dict, tts_log: list[dict]) -> dict:
    stt = entry.get("stt") or {}
    transcript = stt.get("text") or entry.get("instruction") or ""
    ref = normalise(row["reference"] or case["instruction"])
    expected_callsign = None if case["expected_status"] == "NO REPLY" and case["id"] == "22" else TEST_CALLSIGN
    tts = find_tts(tts_log, entry)
    result = {"time": row["time"], "case": int(row["case"]), "attempt": row["attempt"], "use": row["use"],
              "reference": " ".join(ref), "transcript": transcript,
              "word_errors": word_errors(ref, normalise(transcript)), "ref_words": len(ref),
              "callsign": entry.get("callsign") or "", "callsign_ok": entry.get("callsign") == expected_callsign,
              "stt_ms": stt.get("latency_ms"), "llm_ms": (entry.get("response") or {}).get("latency_ms"),
              "engine_ms": entry.get("engine_ms"), "synth_ms": tts.get("synth_ms"),
              "e2e_ms": tts.get("e2e_ms"), "audio_s": tts.get("audio_s"), "note": row["note"]}
    if row["use"] == "yes":
        result.update(check(case, entry))
    return result


# Summary
def pct(n: int, total: int) -> str:
    return f"{n}/{total} ({100 * n / total:.0f}%)" if total else "-"


def spread(values: list) -> str:
    v = sorted(x for x in values if isinstance(x, (int, float)))
    if not v:
        return "-"
    p90 = v[max(0, int(round(0.9 * len(v))) - 1)]
    return f"median {statistics.median(v):.0f}, p90 {p90:.0f}, max {v[-1]:.0f} (n={len(v)})"


def summary(rows: list[dict]):
    counted = [r for r in rows if r["use"] == "yes"]
    by_case = {}
    for r in sorted(counted, key=lambda r: (r["case"], int(r["attempt"]))):
        by_case.setdefault(r["case"], []).append(r)

    print("\nCase  attempts  first   final   transcript of the last attempt")
    for case, runs in by_case.items():
        first, last = runs[0], runs[-1]
        print(f"{case:>4}  {len(runs):>8}  {'OK  ' if first['passed'] else 'FAIL'}    "
              f"{'OK  ' if last['passed'] else 'FAIL'}    {last['transcript'][:60]}")

    print("\nGroup                      first attempt   final")
    for group, ids in GROUPS.items():
        runs = [by_case[i] for i in ids if i in by_case]
        print(f"{group:<26} {pct(sum(r[0]['passed'] for r in runs), len(runs)):<15} "
              f"{pct(sum(r[-1]['passed'] for r in runs), len(runs))}")
    all_runs = list(by_case.values())
    print(f"{'Total':<26} {pct(sum(r[0]['passed'] for r in all_runs), len(all_runs)):<15} "
          f"{pct(sum(r[-1]['passed'] for r in all_runs), len(all_runs))}")
    print(f"Transmissions counted: {len(counted)} (repeats included)")

    stt_rows = [r for r in rows if r["use"] in ("yes", "stt")]
    errors, words = sum(r["word_errors"] for r in stt_rows), sum(r["ref_words"] for r in stt_rows)
    exact = sum(r["word_errors"] == 0 for r in stt_rows)
    print(f"\nSpeech recognition ({len(stt_rows)} transmissions)")
    print(f"  word error rate: {errors}/{words} words = {100 * errors / words:.1f}%")
    print(f"  transcripts without any word error: {pct(exact, len(stt_rows))}")
    print(f"  right aircraft addressed: {pct(sum(r['callsign_ok'] for r in stt_rows), len(stt_rows))}")
    wrong = [r for r in stt_rows if r["callsign"] and not r["callsign_ok"]]
    print(f"  a wrong aircraft addressed: {len(wrong)}")

    print("\nTimes in ms (counted transmissions with a pilot answer)")
    answered = [r for r in counted if r.get("e2e_ms") is not None]
    for key, label in (("stt_ms", "speech recognition"), ("llm_ms", "language model"),
                       ("engine_ms", "pilot engine (LLM incl.)"), ("synth_ms", "speech synthesis"),
                       ("e2e_ms", "end of speech -> pilot speaks")):
        print(f"  {label:<30} {spread([r[key] for r in (stt_rows if key == 'stt_ms' else answered)])}")
    print(f"  {'pilot transmission length':<30} {spread([r['audio_s'] * 1000 for r in answered])}")


def main():
    cases = {c["id"]: c for c in read_csv(CASES)}
    log = {e["time"]: e for e in read_jsonl(INTERACTIONS)}
    tts_log = read_jsonl(TTS) if TTS.exists() else []
    rows = []
    for row in read_csv(MAP):
        if row["use"] not in ("yes", "stt"):
            continue
        entry = log.get(row["time"])
        if entry is None:
            print(f"  ! {row['time']} (case {row['case']}): not found in {INTERACTIONS.name}")
            continue
        rows.append(evaluate(row, cases[row["case"]], entry, tts_log))

    RESULTS.mkdir(exist_ok=True)
    out_path = RESULTS / f"spoken_{datetime.now():%Y%m%d_%H%M%S}.csv"
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    summary(rows)
    print(f"\nDetails: {out_path}")


if __name__ == "__main__":
    main()
