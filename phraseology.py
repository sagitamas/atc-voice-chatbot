"""
ICAO radiotelephony pronunciation helpers. Helps to convert airlines, callsigns, flight levels, altitudes, frequencies 
and other numbers into spoken words suitable for text-to-speech (TTS) synthesis.
"""
import csv
import re
from pathlib import Path

AIRLINES_CSV = Path(__file__).resolve().parent / "data" / "airlines.csv"

DIGIT_WORDS = {
    "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four",
    "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "niner",
}

NATO = dict(zip(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    ["alfa", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india",
     "juliett", "kilo", "lima", "mike", "november", "oscar", "papa", "quebec", "romeo",
     "sierra", "tango", "uniform", "victor", "whiskey", "x-ray", "yankee", "zulu"]))

# Manual overridesof the airline database
TELEPHONY_OVERRIDES = {
    "AAL": "American", "ACA": "Air Canada", "AEE": "Aegean", "AFR": "Air France",
    "AUA": "Austrian", "BAW": "Speedbird", "BEL": "Beeline", "CSA": "CSA Lines",
    "DAL": "Delta", "DLH": "Lufthansa", "EIN": "Shamrock", "ELY": "El Al",
    "ETD": "Etihad", "EWG": "Eurowings", "EZY": "Easy", "FDX": "FedEx",
    "FIN": "Finnair", "IBE": "Iberia", "KLM": "KLM", "LOT": "LOT",
    "QTR": "Qatari", "ROT": "Tarom", "RYR": "Ryanair", "SAS": "Scandinavian",
    "SWR": "Swiss", "THY": "Turkish", "UAE": "Emirates", "UAL": "United",
    "WMT": "Wizz Air Malta", "WUK": "Wizz Go", "WZZ": "Wizz Air",
}


def make_title(telephony: str) -> str:
    """Convert a string to title case, but keep short single-word abbreviations in uppercase."""
    t = telephony.strip()
    return t.upper() if len(t) <= 3 and " " not in t else t.title()


def load_telephony(path: Path = AIRLINES_CSV) -> dict:
    """ICAO code -> radio name: database (update_airlines.py) + manual overrides."""
    table = {}
    if path.exists():
        with open(path, encoding="utf-8", newline="") as f:
            table = {r["icao"]: make_title(r["telephony"]) for r in csv.DictReader(f)}
    else:
        print(f"[phraseology] No airline database ({path}) – run: python update_airlines.py")
    table.update(TELEPHONY_OVERRIDES)
    return table


TELEPHONY = load_telephony()


def load_airline_names(path: Path = AIRLINES_CSV) -> dict:
    """ICAO code -> full airline name from the database"""
    if not path.exists():
        return {}
    with open(path, encoding="utf-8", newline="") as f:
        return {r["icao"]: r["name"] for r in csv.DictReader(f) if r.get("name")}


AIRLINE_NAMES = load_airline_names()


def airline_info(callsign: str) -> dict:
    """extract the airline code from a callsign"""
    m = re.match(r"^([A-Z]{2,3})\d", callsign.upper().strip())
    icao = m.group(1) if m else ""
    telephony = TELEPHONY.get(icao)
    return {"icao": icao, "telephony": telephony, "name": AIRLINE_NAMES.get(icao, telephony),
            "known": telephony is not None}


def digits_to_words(s: str) -> str:
    """Says the number digit by digit: '370' -> 'three seven zero'."""
    return " ".join(DIGIT_WORDS[c] for c in str(s) if c.isdigit())


def spoken_callsign(callsign: str) -> str:
    """
    Convert a callsign into ICAO words suitable for TTS:
    Unknown prefixes are spelled out (ICAO alphabet): 'XYZ12' -> 'X-Ray Yankee Zulu one two'.
    """
    cs = callsign.upper().strip()
    m = re.match(r"^([A-Z]{2,3})(\d+)([A-Z]*)$", cs)
    if not m:
        return cs
    prefix, num, suffix = m.groups()
    name = TELEPHONY.get(prefix) or " ".join(NATO[ch].title() for ch in prefix)
    out = f"{name} {digits_to_words(num)}"
    if suffix:
        out += " " + " ".join(NATO[ch] for ch in suffix)
    return out


def spoken_frequency(freq: str) -> str:
    """Radio frequency in ICAO words"""
    whole, _, frac = str(freq).partition(".")
    return f"{digits_to_words(whole)} decimal {digits_to_words(frac)}" if frac else digits_to_words(whole)


def spoken_level(alt_ft) -> str:
    """Level in ICAO words"""
    return f"flight level {digits_to_words(str(round(alt_ft / 100)))}"


def _feet_to_words(n: int) -> str:
    """ICAO altitude in feet"""
    thousands, rest = divmod(n, 1000)
    parts = []
    if thousands:
        parts.append(f"{digits_to_words(str(thousands))} thousand")
    if rest and rest % 100 == 0:
        parts.append(f"{DIGIT_WORDS[str(rest // 100)]} hundred")
    elif rest:
        return digits_to_words(str(n))
    return " ".join(parts)


def to_speech(text: str) -> str:
    """
    Convert a readback into TTS-friendly, speakable text
    """
    t = text
    # Flight level (before callsigns, otherwise 'FL370' would be taken for a callsign)
    t = re.sub(r"\bFL\s?(\d{2,3})\b", lambda m: "flight level " + digits_to_words(m.group(1)), t,
               flags=re.IGNORECASE)
    # Callsigns (e.g. RYR4521, EZY82KB)
    t = re.sub(r"\b[A-Z]{2,3}\d{1,4}[A-Z]{0,2}\b", lambda m: spoken_callsign(m.group(0)), t)
    # Altitude in feet
    t = re.sub(r"\b(\d{3,5})\s*(?:feet|ft)\b", lambda m: _feet_to_words(int(m.group(1))) + " feet", t,
               flags=re.IGNORECASE)
    # Knots
    t = re.sub(r"\b(kts|kt)\b", "knots", t, flags=re.IGNORECASE)
    # Every remaining number digit by digit
    t = re.sub(r"\d+", lambda m: digits_to_words(m.group(0)), t)
    return re.sub(r"\s+", " ", t).strip()