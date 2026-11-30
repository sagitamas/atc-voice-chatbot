"""
Performance limits per aircraft type (ICAO type designator, e.g. "A320"):
maximum flight level and minimum and maximum speed (knots).

Where the values come from, field by field (the first one that has the value wins):
  1. data/aircraft_limits_manual.csv - checked / corrected by hand; never overwritten
  2. data/aircraft_limits_openap.csv - generated from OpenAP by tools/build_aircraft_limits.py
  3. the defaults in config.py - for unknown types and missing values

The minimum speed is the approach speed: a lower bound (at cruise levels the real minimum is higher).
"""
import csv
from functools import lru_cache
from pathlib import Path

import config

DATA = Path(__file__).resolve().parent / "data"
FILES = (DATA / "aircraft_limits_openap.csv", DATA / "aircraft_limits_manual.csv") # later wins
FIELDS = ("name", "max_fl", "min_kt", "max_kt", "source")


@lru_cache(maxsize=1)
def _table() -> dict[str, dict]:
    """type -> the merged non-empty fields of both files."""
    table: dict[str, dict] = {}
    for path in FILES:
        if not path.exists():
            continue
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                actype = (row.get("type") or "").strip().upper()
                if not actype:
                    continue
                entry = table.setdefault(actype, {"sources": []})
                for key in FIELDS:
                    value = (row.get(key) or "").strip()
                    if value and key != "source":
                        entry[key] = value
                if (row.get("source") or "").strip():
                    entry["sources"].append(row["source"].strip())
    return table


def _number(value, cast=float):
    try:
        return cast(float(value))
    except (TypeError, ValueError):
        return None


def limits_for(actype: str | None) -> dict:
    """
    The limits of an aircraft type; missing values (or an unknown type) fall back to config.py.
    Returns {"type", "name", "max_alt_ft", "min_kt", "max_kt", "source", "known"}.
    """
    key = (actype or "").strip().upper()
    row = _table().get(key, {})
    max_fl = _number(row.get("max_fl"), int)
    min_kt = _number(row.get("min_kt"), int) or config.MIN_SPEED_KT
    max_kt = _number(row.get("max_kt"), int) or config.MAX_SPEED_KT
    if min_kt >= max_kt: # inconsistent row: fall back to the defaults
        min_kt, max_kt = config.MIN_SPEED_KT, config.MAX_SPEED_KT
    return {
        "type": key or None,
        "name": row.get("name", ""),
        "max_alt_ft": max_fl * 100 if max_fl else config.MAX_LEVEL_FT,
        "min_kt": min_kt,
        "max_kt": max_kt,
        "source": "; ".join(row.get("sources", [])) or "default (config.py)",
        "known": bool(row),
    }


def describe(limits: dict) -> str:
    """Short text for prompts and the UI: 'up to FL410, 140-350 kt'."""
    return f"up to FL{limits['max_alt_ft'] // 100}, {limits['min_kt']}-{limits['max_kt']} kt"
