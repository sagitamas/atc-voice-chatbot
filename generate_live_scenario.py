"""
Responsible for generating a live BlueSky scenario file (.scn) based on real-time aircraft data from the adsb.lol API.
The script fetches aircraft data within a specified radius of Budapest, filters the aircraft based on altitude and speed, and generates a BlueSky scenario file that includes the aircraft and ATC sectors.
"""

import requests
import os
import json
from datetime import datetime, timezone
from pathlib import Path
from sectors import load_sectors, sector_of
from zoneinfo import ZoneInfo
import config

# Configuration
# Budapest
LAT = 47.4979
LON = 19.0402
RADIUS = 100 # nautical miles around Budapest to fetch aircraft data
MIN_ALT_FT = 1000
MIN_GS_KTS = 150
MAX_AIRCRAFT = 50
OUTPUT_DIR = str(Path(__file__).resolve().parent / "bluesky" / "scenario")
OUTPUT_FILE = "budapest_live.scn"
INFO_FILE = "budapest_live_info.json"
INFO_OUTPUT_PATH = str(Path(__file__).resolve().parent / "data" / INFO_FILE)
API_URL = f"https://api.adsb.lol/v2/point/{LAT}/{LON}/{RADIUS}"

def save_info(number_of_aircraft: int):
    """Save the metadata about the generated scenario (timestamp, date, radius, aircraft count) to a JSON file."""
    info = {
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "utc": datetime.now(timezone.utc).strftime("%H:%M:%S"),
        "radius_nm": RADIUS,
        "aircraft_count": number_of_aircraft
    }
    
    with open(INFO_OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(info, f)



def fetch_aircraft():
    """Fetches the live aircraft data."""
    print(f"[API] Query: {API_URL}")
    try:
        headers = {"User-Agent": "ATC-Education-Bot/1.0"}
        resp = requests.get(API_URL, timeout=10, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        aircraft = data.get("ac", [])
        print(f"[API] {len(aircraft)} aircraft found within {RADIUS} nm")
        return aircraft
    except requests.RequestException as e:
        print(f"[API] Error: {e}")
        return []


def filter_aircraft(aircraft_list):
    """Keeps the useful, en-route aircraft."""
    filtered = []
    for ac in aircraft_list:
        callsign = ac.get("flight", "").strip()
        lat = ac.get("lat")
        lon = ac.get("lon")
        alt_baro = ac.get("alt_baro")
        gs = ac.get("gs")
        track = ac.get("track")

        # Skip if data is incomplete
        if not all([callsign, lat, lon, alt_baro, gs, track]):
            continue

        # Skip low / on-ground aircraft
        if isinstance(alt_baro, str):
            continue
        if alt_baro < MIN_ALT_FT:
            continue

        # Skip very slow aircraft (helicopters, light aircraft)
        if gs < MIN_GS_KTS:
            continue

        filtered.append({
            'callsign': callsign.replace(" ", ""),
            'lat': round(lat, 4),
            'lon': round(lon, 4),
            'alt_ft': int(alt_baro),
            'hdg': int(track),
            'spd_kts': int(gs),
            'type': ac.get("t", "N/A"),
        })

    # Keep only the highest aircraft (en-route traffic)
    filtered.sort(key=lambda x: x['alt_ft'], reverse=True)
    return filtered[:MAX_AIRCRAFT]


def add_demo_aircraft(aircraft_list):
    """Puts the demo aircraft (config.DEMO_AIRCRAFT) first; a live aircraft with the same callsign is dropped."""
    demo = [dict(ac) for ac in config.DEMO_AIRCRAFT]
    demo_callsigns = {ac["callsign"] for ac in demo}
    return demo + [ac for ac in aircraft_list if ac["callsign"] not in demo_callsigns]


def tas_to_cas_kts(tas_kts, alt_ft):
    """
    True airspeed (TAS) -> calibrated airspeed (CAS), using the ISA atmosphere.
    The API gives ground speed (GS), which we take as TAS (no wind).
    BlueSky's CRE command expects CAS, hence the conversion.
    """
    import math
    g0, R, gamma = 9.80665, 287.05287, 1.4
    p0, rho0 = 101325.0, 1.225
    h = alt_ft * 0.3048
    if h <= 11000:
        T = 288.15 - 0.0065 * h
        p = p0 * (T / 288.15) ** (g0 / (0.0065 * R))
    else:
        T = 216.65
        p = 22632.06 * math.exp(-g0 * (h - 11000) / (R * T))
    rho = p / (R * T)
    tas = tas_kts * 0.514444
    qc = p * ((1 + (gamma - 1) / (2 * gamma) * rho / p * tas ** 2) ** (gamma / (gamma - 1)) - 1)
    cas = math.sqrt(2 * gamma / (gamma - 1) * p0 / rho0 * ((qc / p0 + 1) ** ((gamma - 1) / gamma) - 1))
    return int(round(cas / 0.514444))


def fl_from_ft(alt_ft):
    """Rounds feet to a flight level altitude (e.g. 35040 → 35000, i.e. FL350)."""
    return round(alt_ft / 100) * 100


def sector_lines(sectors):
    """BlueSky commands for the sectors: one POLY area + its colour per sector."""
    if not sectors:
        return []
    lines = ["; ATC sectors (data/sectors.json) - ground-projected, every sector covers all levels",
             "; own = Budapest sectors (trainee), neighbour = adjacent ACCs (handover targets)",
             "; name     role       callsign / frequency"]
    for s in sectors:
        lines.append(f";   {s['name']:7} {s.get('role', 'own'):10} {s['callsign']} {s['frequency']}")
    for s in sectors:
        coords = " ".join(f"{lat} {lon}" for lat, lon in s["points"])
        lines.append(f"00:00:00.00>POLY {s['name']} {coords}")
        if s.get("colour"):
            r, g, b = s["colour"]
            lines.append(f"00:00:00.00>COLOUR {s['name']} {r} {g} {b}")
    lines.append("")
    return lines

def generate_scn(aircraft_list, sectors=None):
    """Generates the content of the BlueSky SCN file."""
    sectors = sectors or []
    utc = datetime.now(timezone.utc)
    local = utc.astimezone(ZoneInfo("Europe/Budapest"))
    now = f"{utc:%Y-%m-%d %H:%M:%S} UTC"
    lines = []

    lines.append(f"; ============================================================")
    lines.append(f"; budapest_live.scn")
    lines.append(f"; Generated from live aircraft data: {now} ({local:%H:%M:%S} Budapest time)")
    lines.append(f"; Source: adsb.lol API, within {RADIUS} nm of Budapest")
    lines.append(f"; {len(aircraft_list)} aircraft")
    lines.append(f"; ============================================================")
    lines.append("")
    lines.append("; Chatbot plugins (ZMQ state queries + TCP command receiver)")
    lines.append("00:00:00.00>PLUGINS LOAD STATE_READER")
    lines.append("00:00:00.00>PLUGINS LOAD COMMAND_RECEIVER")
    lines.append("")
    lines.append("; View setup - Budapest")
    lines.append("00:00:00.00>DT 1")
    lines.append("00:00:00.00>PAN 47.5 19.0")
    lines.append("00:00:00.00>ZOOM 1.0")
    lines.append("")
    lines.extend(sector_lines(sectors))

    for i, ac in enumerate(aircraft_list, 1):
        t = f"00:00:{i:02d}.00"
        alt = fl_from_ft(ac['alt_ft'])
        cas = tas_to_cas_kts(ac['spd_kts'], alt)
        sector = sector_of(ac['lat'], ac['lon'], sectors) if sectors else None
        where = f", sector {sector}" if sector else (", outside the sectors" if sectors else "")

        lines.append(f"; {i}. {ac['callsign']} - {ac['type']}, {ac['alt_ft']} ft, heading {ac['hdg']} deg, "
                     f"GS {ac['spd_kts']} kt -> CAS {cas} kt{where}")
        lines.append(f"{t}>CRE {ac['callsign']} {ac['type']} {ac['lat']} {ac['lon']} {ac['hdg']} {alt} {cas}")
        lines.append("")

    lines.append(f"; Start the simulation")
    lines.append(f"00:00:{len(aircraft_list)+2:02d}.00>OP")

    return "\n".join(lines)


def save_scn(content):
    """Saves the SCN file."""
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, OUTPUT_FILE)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"[SCN] Saved: {path}")
    return path


def main():
    """Fetch, filter, generate, save. Returns the .scn path, or None on failure."""
    # 1. Fetch
    raw = fetch_aircraft()
    if not raw:
        print("[!] Could not fetch any data.")
        return None

    # 2. Filter
    aircraft = add_demo_aircraft(filter_aircraft(raw))
    if not aircraft:
        print("[!] No suitable aircraft left after filtering.")
        return None
    if config.DEMO_AIRCRAFT:
        print(f"[Demo] Added: {', '.join(ac['callsign'] for ac in config.DEMO_AIRCRAFT)}")

    print(f"\n[After filtering] {len(aircraft)} aircraft go into the simulation:")
    for ac in aircraft:
        print(f"  {ac['callsign']:10} {ac['type']:6} FL{ac['alt_ft']//100:03d}  {ac['hdg']:3} deg  {ac['spd_kts']} kt")

    # 3. Generate the SCN (+ the ATC sectors)
    sectors = load_sectors()
    scn_content = generate_scn(aircraft, sectors)
    print(f"\n[SCN content]\n" + "\n".join(l for l in scn_content.splitlines() if ">POLY " not in l))
    if sectors:
        print(f"[Sectors] {len(sectors)} sectors written: {', '.join(s['name'] for s in sectors)}")

    # 4. Save
    path = save_scn(scn_content)
    save_info(len(aircraft))
    print(f"\n[Done] Data fetched, filtered, SCN generated and saved. You can now load it in BlueSky.")
    return path


if __name__ == "__main__":
    main()
