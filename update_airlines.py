"""
Downloads the OpenFlights airline database and saves the radio callsigns
(ICAO telephony designators) to data/airlines.csv, which phraseology.py loads.

Source: https://github.com/jpatokal/openflights (airlines.dat, ODbL licence)
The database is not fully up to date: newer or renamed airlines can be added or
corrected in the TELEPHONY_OVERRIDES dict in phraseology.py.
"""

import csv
import io
from pathlib import Path

import requests

URL = "https://raw.githubusercontent.com/jpatokal/openflights/master/data/airlines.dat"
OUT = Path(__file__).resolve().parent / "data" / "airlines.csv"


def main():
    print(f"Downloading: {URL}")
    resp = requests.get(URL, timeout=30)
    resp.raise_for_status()

    # Columns: id, name, alias, IATA, ICAO, callsign, country, active
    best = {}
    for r in csv.reader(io.StringIO(resp.content.decode("utf-8"))):
        if len(r) < 8:
            continue
        icao, telephony, name, active = r[4].strip().upper(), r[5].strip(), r[1].strip(), r[7].strip()
        if len(icao) != 3 or not icao.isalpha() or telephony in ("", r"\N"):
            continue
        # A code can have several entries: the active airline takes precedence
        if icao not in best or (active == "Y" and best[icao][2] != "Y"):
            best[icao] = (telephony, name, active)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["icao", "telephony", "name", "active"])
        for icao in sorted(best):
            w.writerow([icao, *best[icao]])
    print(f"{len(best)} airlines saved: {OUT}")


if __name__ == "__main__":
    main()
