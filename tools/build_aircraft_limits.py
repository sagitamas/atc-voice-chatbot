"""
Builds data/aircraft_limits_openap.csv: performance limits per aircraft type from the open
OpenAP aircraft performance model (TU Delft, LGPL-3.0; Sun, Hoekstra & Ellerbroek, Aerospace 2020).

  max_fl  maximum flight level   <- OpenAP aircraft file: ceiling (m)
  max_kt  maximum speed (VMO)    <- OpenAP aircraft file: vmo (kt)
  min_kt  minimum speed          <- OpenAP WRAP: mean final-approach airspeed (only ~18 types);
                                    a lower bound - at cruise levels the real minimum is higher

OpenAP synonyms (similar types) are added as their own rows, except the ones mapping a turboprop
to a jet. Implausible values are left out and reported, so they can be checked and entered by hand
in data/aircraft_limits_manual.csv (that file wins over this one; it is never overwritten).

Usage (needs only the OpenAP data files, not a working OpenAP installation, so any Python works):
    pip download openap --no-deps -d tmp && unzip tmp/openap-*.whl -d tmp
    python tools/build_aircraft_limits.py tmp/openap/data
The current data/aircraft_limits_openap.csv was built from OpenAP 2.6.2 (30 Nov 2026).
or, where openap is installed:
    python tools/build_aircraft_limits.py
"""
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "data" / "aircraft_limits_openap.csv"
FIELDS = ["type", "name", "max_fl", "min_kt", "max_kt", "source"] # the "check" notes are only printed

FT_PER_M = 3.28084
KT_PER_MS = 1.943844
# Synonyms that are not left in: OpenAP maps the ATR turboprops to the Embraer 145 jet
SKIP_SYNONYMS = {"AT72", "AT75", "AT76"}
# Plausibility ranges for airliners and business jets
VMO_RANGE = (200, 400)
CEILING_FT_RANGE = (20000, 52000)


def openap_data_dir(arg: str | None) -> Path:
    if arg:
        return Path(arg)
    try:
        import openap
    except ImportError:
        sys.exit("OpenAP data not found: give the path of openap/data, or install openap (see the docstring).")
    return Path(openap.__file__).resolve().parent / "data"


def simple_yaml(path: Path) -> dict:
    """The top-level 'key: value' lines of an OpenAP aircraft file (enough for name, ceiling, vmo)."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([a-z_]+):\s*(\S.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def approach_speed_kt(wrap_file: Path) -> int | None:
    """Mean final-approach airspeed (WRAP 'fa_va_avg', m/s) in knots, rounded to 5 kt."""
    if not wrap_file.exists():
        return None
    for line in wrap_file.read_text(encoding="utf-8").splitlines():
        if line.startswith("fa_va_avg"):
            opt = number(line.split()[4]) # columns: variable, phase, name (3 words), opt, min, max ...
            return int(round(opt * KT_PER_MS / 5) * 5) if opt else None
    return None


def row_for(actype: str, data: Path, source: str) -> dict:
    """One CSV row from the OpenAP files of `actype`; implausible values are left empty and noted."""
    ac = simple_yaml(data / "aircraft" / f"{actype.lower()}.yml")
    checks = []
    ceiling_m, vmo = number(ac.get("ceiling")), number(ac.get("vmo"))

    max_fl = None
    if ceiling_m:
        ceiling_ft = ceiling_m * FT_PER_M
        if CEILING_FT_RANGE[0] <= ceiling_ft <= CEILING_FT_RANGE[1]:
            max_fl = int(round(ceiling_ft / 1000) * 10) # nearest 1000 ft, as a flight level
        else:
            checks.append(f"ceiling {ceiling_ft:.0f} ft implausible")
    else:
        checks.append("no ceiling")
    if vmo is None:
        checks.append("no VMO")
    elif not VMO_RANGE[0] <= vmo <= VMO_RANGE[1]:
        checks.append(f"VMO {vmo:.0f} kt implausible")
        vmo = None
    min_kt = approach_speed_kt(data / "wrap" / f"{actype.lower()}.txt")
    if min_kt is None:
        checks.append("no approach speed")

    return {"type": actype.upper(), "name": ac.get("aircraft", ""),
            "max_fl": max_fl or "", "min_kt": min_kt or "", "max_kt": int(vmo) if vmo else "",
            "source": source, "check": "; ".join(checks)}


def main():
    data = openap_data_dir(sys.argv[1] if len(sys.argv) > 1 else None)
    rows = {}
    for path in sorted((data / "aircraft").glob("*.yml")):
        rows[path.stem.upper()] = row_for(path.stem, data, "OpenAP")
    with open(data / "aircraft" / "_synonym.csv", encoding="utf-8", newline="") as f:
        for syn in csv.DictReader(f):
            orig, new = syn["orig"].upper(), syn["new"].upper()
            if orig in rows or orig in SKIP_SYNONYMS or new not in rows:
                continue
            rows[orig] = {**rows[new], "type": orig, "name": f"(similar to {rows[new]['name']})",
                          "source": f"OpenAP, synonym of {new}"}

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows[t] for t in sorted(rows))
    flagged = [r for r in rows.values() if r["check"] and r["check"] != "no approach speed"]
    print(f"{len(rows)} types written to {OUTPUT}")
    for r in flagged:
        print(f"  check {r['type']}: {r['check']}")


if __name__ == "__main__":
    main()
