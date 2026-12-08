"""

Builds data/sectors.json from the VATGlasses dataset: the three Hungarian (LHCC) ACC
sectors plus one neighbouring sector per adjacent country, so an aircraft leaving
Hungary in any direction enters a sector with its own frequency.
generate_live_scenario.py writes them into the .scn file (BlueSky POLY areas).

Source: VATGlasses data – https://github.com/lennycolton/vatglasses-data

Simplification: sectors are only separated laterally, which means projection on the
ground, so every sector covers all levels.
"""

import json
import math
from datetime import date
from pathlib import Path

import requests

BASE_URL = "https://raw.githubusercontent.com/lennycolton/vatglasses-data/main/data/"
OUT = Path(__file__).resolve().parent / "data" / "sectors.json"

# Own sectors
# name -> VATGlasses airspace id, lower limit of the level band used, VATSIM position (frequency)
OWN_FILE = "lh.json"
OWN_SECTORS = {
    "WEST":  {"vg_id": "West Mid",    "vg_min": 305, "position": "LHCC_W_CTR", "colour": (200, 170, 110)},
    "EAST":  {"vg_id": "East Upper",  "vg_min": 345, "position": "LHCC_CTR",   "colour": (110, 170, 200)},
    "NORTH": {"vg_id": "North Upper", "vg_min": 345, "position": "LHCC_N_CTR", "colour": (150, 200, 120)},
}

# Neighbour sectors
NEIGHBOUR_DEPTH_NM = 60 # width of the neighbour band around Hungary
NEIGHBOUR_LEVEL_FL = 350 # level band whose shapes are used
NEIGHBOUR_COLOUR = (110, 110, 110)
# name -> VATGlasses file, airspace group of that ACC, country
NEIGHBOURS = {
    "LOVV": {"file": "lo.json", "group": "ACC",  "country": "Austria"},
    "LZBB": {"file": "lz.json", "group": "ACC",  "country": "Slovakia"},
    "UKLV": {"file": "uk.json", "group": "UKLV", "country": "Ukraine"},
    "LRBB": {"file": "lr.json", "group": "ACC",  "country": "Romania"},
    "LYBA": {"file": "bk-la-ld-lj-lq-lw-ly.json", "group": "LYBA", "country": "Serbia"},
    "LDZO": {"file": "bk-la-ld-lj-lq-lw-ly.json", "group": "LDZO", "country": "Croatia"},
    "LJLA": {"file": "bk-la-ld-lj-lq-lw-ly.json", "group": "LJLA", "country": "Slovenia"},
}

# Local flat projection (nautical miles) for the geometry work
LAT0 = 47.2
KX = 60 * math.cos(math.radians(LAT0))


def to_nm(lat, lon):
    return (lon * KX, lat * 60)


def to_deg(x, y):
    return (round(y / 60, 6), round(x / KX, 6))      # (lat, lon), ~0.1 m


def dms_to_deg(s: str) -> float:
    """VATGlasses coordinate 'DDMMSS' / 'DDDMMSS' (optionally signed) -> decimal degrees."""
    s = s.strip()
    sign = -1 if s.startswith("-") else 1
    s = s.lstrip("+-")
    deg, minutes, sec = int(s[:-4]), int(s[-4:-2]), int(s[-2:])
    return sign * (deg + minutes / 60 + sec / 3600)


def vg_points(sector: dict) -> list:
    """VATGlasses sector -> [[lat, lon], ...] in degrees, without a repeated closing point."""
    pts = [[round(dms_to_deg(lat), 5), round(dms_to_deg(lon), 5)] for lat, lon in sector["points"]]
    if pts[0] == pts[-1]:
        pts.pop()
    return pts


def download(name: str) -> dict:
    print(f"Downloading: {BASE_URL}{name}")
    resp = requests.get(BASE_URL + name, timeout=30)
    resp.raise_for_status()
    return resp.json()


# Own sectors
def build_own(data: dict) -> list:
    sectors = []
    for name, spec in OWN_SECTORS.items():
        shape = next((sec for a in data["airspace"] if a.get("id") == spec["vg_id"]
                      for sec in a.get("sectors", []) if sec.get("min") == spec["vg_min"]), None)
        if shape is None:
            raise KeyError(f"Sector '{spec['vg_id']}' (min FL{spec['vg_min']}) not found in {OWN_FILE}")
        pos = data["positions"][spec["position"]]
        sectors.append({
            "name": name, "role": "own", "country": "Hungary",
            "callsign": pos["callsign"], "frequency": pos["frequency"],
            "vatsim_position": spec["position"], "colour": list(spec["colour"]),
            "points": vg_points(shape),                       # [[lat, lon], ...]
        })
    return sectors


# Neighbour sectors
def country_shape(data: dict, group: str):
    """
    Union of the country's ACC sectors at NEIGHBOUR_LEVEL_FL + the position owning the
    sector closest to Hungary (its first owner gives callsign / frequency).
    """
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    polys = []
    for a in data["airspace"]:
        if a.get("group") != group:
            continue
        for sec in a.get("sectors", []):
            if sec.get("min", 0) <= NEIGHBOUR_LEVEL_FL <= sec.get("max", 999):
                poly = Polygon([to_nm(lat, lon) for lat, lon in vg_points(sec)]).buffer(0)
                polys.append((poly, a.get("owner", [])))
    if not polys:
        raise KeyError(f"No sectors of group {group} at FL{NEIGHBOUR_LEVEL_FL}")
    return unary_union([p for p, _ in polys]), polys


def polygon_parts(geom):
    from shapely.geometry import Polygon, MultiPolygon, GeometryCollection
    if isinstance(geom, Polygon):
        return [geom] if not geom.is_empty else []
    if isinstance(geom, (MultiPolygon, GeometryCollection)):
        return [g for g in geom.geoms if isinstance(g, Polygon) and not g.is_empty]
    return []


def export_points(part) -> list:
    """Polygon (NM) -> [[lat, lon], ...] in degrees, as a simple (non-self-intersecting) ring.
    Vertices closer than ~20 m are merged first: the unions/differences leave near-duplicate
    points that can make the ring cross itself after rounding."""
    from shapely.geometry import Polygon
    part = part.simplify(0.01, preserve_topology=True)            # 0.01 NM ≈ 18 m
    pts = [list(to_deg(x, y)) for x, y in part.exterior.coords][:-1]
    ring = Polygon([(lon, lat) for lat, lon in pts])
    if not ring.is_valid:                                          # last resort: repair, keep the main piece
        fixed = max(polygon_parts(ring.buffer(0)), key=lambda p: p.area)
        pts = [[round(lat, 6), round(lon, 6)] for lon, lat in fixed.exterior.coords][:-1]
    return pts


def build_neighbours(own: list, files: dict) -> list:
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    hungary = unary_union([Polygon([to_nm(lat, lon) for lat, lon in s["points"]]) for s in own])
    ring = hungary.buffer(NEIGHBOUR_DEPTH_NM).difference(hungary)

    shapes, owners = {}, {}
    taken = None
    for name, spec in NEIGHBOURS.items():
        union, polys = country_shape(files[spec["file"]], spec["group"])
        part = union.intersection(ring)
        if taken is not None:
            part = part.difference(taken)          # overlap between two datasets: first one keeps it
        shapes[name] = part
        taken = part if taken is None else taken.union(part)
        # Frequency: first owner of the country's sector with the most area near Hungary
        near = hungary.buffer(20)
        best = max(polys, key=lambda po: po[0].intersection(near).area)
        owners[name] = best[1]

    # Gaps in the band (datasets don't meet exactly, or no data): give each gap to the
    # neighbour it shares the longest edge with (or the nearest one).
    gaps = polygon_parts(ring.difference(taken))
    for g in gaps:
        def shared(n):
            return g.boundary.intersection(shapes[n].buffer(0.01)).length
        target = max(shapes, key=shared)
        if shared(target) == 0:
            target = min(shapes, key=lambda n: shapes[n].distance(g))
        shapes[target] = shapes[target].union(g)

    sectors = []
    for name, spec in NEIGHBOURS.items():
        parts = sorted(polygon_parts(shapes[name].buffer(0)), key=lambda p: -p.area)
        data = files[spec["file"]]
        owner = next((o for o in owners[name] if o in data["positions"]), None)
        pos = data["positions"].get(owner, {})
        for i, part in enumerate(parts):
            if part.area < 1:
                continue
            sector_name = name if i == 0 else f"{name}_{i + 1}"
            pts = export_points(part)
            sectors.append({
                "name": sector_name, "role": "neighbour", "country": spec["country"],
                "callsign": pos.get("callsign", spec["country"]), "frequency": pos.get("frequency", ""),
                "vatsim_position": owner, "colour": list(NEIGHBOUR_COLOUR),
                "points": pts,
            })
    return sectors


def main():
    own_data = download(OWN_FILE)
    own = build_own(own_data)
    files = {f: download(f) for f in sorted({n["file"] for n in NEIGHBOURS.values()})}
    neighbours = build_neighbours(own, files)

    result = {
        "source": BASE_URL,
        "licence": "VATGlasses data, CC BY-NC-SA 4.0 (VATSIM sectorisation, not official AIP data)",
        "simplification": "ground-projected sectors, no vertical split (each sector covers all levels); "
                          f"neighbour sectors are a {NEIGHBOUR_DEPTH_NM} NM band around Hungary",
        "updated": date.today().isoformat(),
        "sectors": own + neighbours,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1), encoding="utf-8")
    for s in result["sectors"]:
        print(f"  {s['name']:7} {s['role']:9} {s['callsign']:18} {s['frequency']:8} ({len(s['points'])} points)")
    print(f"{len(result['sectors'])} sectors saved: {OUT}")


if __name__ == "__main__":
    main()
