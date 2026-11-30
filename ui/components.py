"""
Formatting helpers and UI building blocks shared by the pages.
"""

from dash import html

from geo import distance_bearing  # noqa: F401 – re-exported for the pages
from phraseology import airline_info, spoken_callsign
import sectors

VS_LEVEL_FPM = 200 # |vertical speed| below this counts as level flight
STATUS_COLORS = {"ACCEPT": "#3fb950", "UNABLE": "#e3873b", "SAY_AGAIN": "#d29922", "ACKNOWLEDGE": "#4ea1ff"}
NEIGHBOUR_PALETTE = ["#e07b91", "#b48ead", "#d08770", "#8fbcbb", "#ebcb8b", "#a3be8c"]

def freq_colour(freq: str | None) -> str:
    """Own sectors: their radar colour; neighbours: a palette colour; unknown frequency: muted grey."""
    s = sectors.by_frequency(freq)
    if s is None:
        return "var(--muted)"
    if s.get("role", "own") == "own" and s.get("colour"):
        r, g, b = s["colour"]
        return f"rgb({r}, {g}, {b})"
    neighbours = [x for x in sectors.all_sectors() if x.get("role", "own") != "own"]
    i = next(i for i, x in enumerate(neighbours) if x["frequency"] == freq)
    return NEIGHBOUR_PALETTE[i % len(NEIGHBOUR_PALETTE)]

def freq_badge(freq: str | None, text: str | None = None):
    """The frequency as a small coloured badge (text defaults to the frequency itself)."""
    c = freq_colour(freq)
    return html.Span(text or freq or "–", className="freq", style={"color": c, "borderColor": c})

# Formatting 
def fmt_fl(alt_ft) -> str:
    """37000 -> 'FL370'."""
    return f"FL{round(alt_ft / 100):03d}" if alt_ft is not None else "-"


def fmt_ft(alt_ft) -> str:
    return f"{alt_ft:,} ft" if alt_ft is not None else "-"


def vertical(vs_fpm) -> tuple[str, str]:
    """Vertical speed -> (arrow + rate, word): (\"↓ 1,800 fpm\", \"descending\")."""
    if vs_fpm is None:
        return "-", ""
    if vs_fpm > VS_LEVEL_FPM:
        return f"↑ {vs_fpm:,} fpm", "climbing"
    if vs_fpm < -VS_LEVEL_FPM:
        return f"↓ {-vs_fpm:,} fpm", "descending"
    return "level", "level flight"


def fmt_state(s: dict) -> str:
    """One line: 'WZZ9655 (Wizz Air niner six five five) | FL370 | HDG 014° | 280 kt | lat, lon'."""
    return (f"{s['callsign']} ({spoken_callsign(s['callsign'])})  |  "
            f"{fmt_fl(s['alt_ft'])}  |  HDG {s['hdg']:03d}°  |  "
            f"{s['spd_kts']} kt  |  {s['lat']}, {s['lon']}")


def aircraft_label(a: dict) -> str:
    """Dropdown label - searchable by callsign, airline radio name and type."""
    info = airline_info(a["callsign"])
    parts = [a["callsign"], info["telephony"] or "unknown airline"]
    if a.get("type"):
        parts.append(a["type"])
    return "  ·  ".join(parts)


def aircraft_options(traffic: list[dict] | None) -> list[dict]:
    return [{"label": aircraft_label(a), "value": a["callsign"]}
            for a in sorted(traffic or [], key=lambda a: a["callsign"])]


# Building blocks
def page_header(title: str, subtitle: str):
    return html.Div(className="page-header", children=[html.H1(title), html.P(subtitle)])


def tile(label: str, value, sub: str = "", cls: str = ""):
    return html.Div(className=f"tile {cls}".strip(), children=[
        html.Div(label, className="tile-label"),
        html.Div(value, className="tile-value"),
        html.Div(sub, className="tile-sub"),
    ])


def placeholder(text: str, cls: str = ""):
    return html.Div(text, className=f"placeholder {cls}".strip())


def target_view(r: dict):
    """
    The 'Addressed: …' line of a handle() result.
    Returns (children, className, first line, method) - method: recognised | given | None.
    """
    cs = r.get("callsign")
    if not cs:
        return "Addressed: ✘ " + str(r.get("error") or "not recognised"), "target error", "", None
    method = "recognised" if r.get("callsign_source") == "resolver" else "given"
    head = f"Addressed: {cs} - {method} highlighted on radar"
    children = [html.Div(head)]
    if r.get("state"):
        children.append(html.Div(fmt_state(r["state"]), className="sub"))
    return children, "target ok", head, method

# Details of one aircraft
def angle_diff(a, b) -> float:
    return abs((a - b + 180) % 360 - 180)


def autopilot_targets(a: dict) -> dict:
    """Autopilot targets and whether the aircraft is still moving towards them."""
    sel_alt, sel_hdg = a.get("sel_alt_ft"), a.get("sel_hdg")
    if "sel_spd_kts" in a:
        spd, spd_moving = f"{a['sel_spd_kts']} kt", abs(a["sel_spd_kts"] - a["spd_kts"]) > 3
    elif "sel_mach" in a:
        spd, spd_moving = f"M{a['sel_mach']:.2f}", abs(a["sel_mach"] - a.get("mach", 0)) > 0.005
    else:
        spd, spd_moving = "-", False
    return {
        "alt": fmt_fl(sel_alt) if sel_alt is not None else "-",
        "alt_moving": sel_alt is not None and abs(sel_alt - a["alt_ft"]) > 100,
        "hdg": f"{sel_hdg:03d}°" if sel_hdg is not None else "-",
        "hdg_moving": sel_hdg is not None and angle_diff(sel_hdg, a["hdg"]) > 2,
        "spd": spd, "spd_moving": spd_moving,
    }