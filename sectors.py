"""
The ATC sectors of data/sectors.json (made by update_sectors.py) for the running system:
which sector an aircraft is in, who controls it and on which frequency.
"""
import json
from functools import lru_cache
from math import cos, radians, sin
from pathlib import Path

LOOKAHEAD_S = 900 # how far ahead the border crossing is predicted
STEP_S = 5 # prediction step
SECTORS_FILE = Path(__file__).resolve().parent / "data" / "sectors.json"


@lru_cache(maxsize=1)
def all_sectors() -> tuple:
    return tuple(load_sectors())


def own_sectors() -> list[dict]:
    """The Budapest sectors (the ones our controller works)."""
    return [s for s in all_sectors() if s.get("role", "own") == "own"]


def by_name(name: str | None) -> dict | None:
    return next((s for s in all_sectors() if s["name"] == name), None)


def by_frequency(freq: str | None) -> dict | None:
    return next((s for s in all_sectors() if s["frequency"] == freq), None)


def sector_at(lat: float, lon: float) -> dict | None:
    """The sector containing the position (None = outside every sector)."""
    return by_name(sector_of(lat, lon, all_sectors()))


def predict_exit(a: dict, lookahead_s: int = LOOKAHEAD_S, step_s: int = STEP_S) -> tuple[int | None, dict | None]:
    """
    When the aircraft leaves its current sector, if it keeps its track and ground speed:
    (seconds until it crosses the border, the next sector) - (None, None) if not within lookahead_s.
    The next sector is None when it flies out of every sector.
    """
    here = sector_at(a["lat"], a["lon"])
    spd = a.get("gs_kts") or a.get("spd_kts") or 0
    trk = radians(a.get("trk", a.get("hdg", 0)))
    if spd <= 0:
        return None, None
    for t in range(step_s, lookahead_s + step_s, step_s):
        d = spd * t / 3600 # NM flown (1 NM = 1/60 degree of latitude)
        lat = a["lat"] + d * cos(trk) / 60
        lon = a["lon"] + d * sin(trk) / (60 * cos(radians(a["lat"])))
        there = sector_at(lat, lon)
        if (there or {}).get("name") != (here or {}).get("name"):
            return t, there
    return None, None


def describe(s: dict | None) -> str:
    return f"{s['name']} - {s['callsign']} {s['frequency']}" if s else "outside the sectors"

def load_sectors(path=SECTORS_FILE):
    """The sectors of data/sectors.json, or an empty list if the file is missing."""
    if not path or not Path(path).exists():
        print(f"[Sectors] {path} not found - no sectors in the scenario (run update_sectors.py)")
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("sectors", [])


def point_in_polygon(lat, lon, points):
    """Ray casting: is (lat, lon) inside the polygon?"""
    inside = False
    j = len(points) - 1
    for i in range(len(points)):
        (lat_i, lon_i), (lat_j, lon_j) = points[i], points[j]
        if (lat_i > lat) != (lat_j > lat):
            if lon < (lon_j - lon_i) * (lat - lat_i) / (lat_j - lat_i) + lon_i:
                inside = not inside
        j = i
    return inside


def sector_of(lat, lon, sectors):
    """Name of the sector containing the position, or None (outside every sector).
    Own sectors come first in sectors.json, so they win on the (metre-wide) shared borders."""
    for s in sectors:
        if point_in_polygon(lat, lon, s["points"]):
            return s["name"]
    return None