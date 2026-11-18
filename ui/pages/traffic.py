"""s
The aircraft in the simulation: search them (callsign, airline radio name or type), see
everything about the selected one, and show it on the radar (light-blue highlight + pan).
Updates live every 2 s.
"""

from datetime import datetime
import json
import dash
import generate_live_scenario
from dash import ALL, Input, Output, callback, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate
from pathlib import Path
from phraseology import airline_info, spoken_callsign
from ui.components import (aircraft_options, distance_bearing, fmt_fl, fmt_ft, page_header,
                           placeholder, tile, vertical)
from ui.state import get_session

dash.register_page(__name__, path="/", name="Traffic", title="Traffic - ATC pilot simulator", order=0)

REFRESH_MS = 2000
HINT = "Selecting an aircraft highlights it in light blue on the radar and centres the view on it."


def layout(**_):
    s = get_session()
    return html.Div([
        page_header("Traffic", _intro()),

        html.Section(className="card", children=[
            html.H2("Find aircraft"),
            html.Div(className="row", children=[
                dcc.Dropdown(id="tr-search", options=aircraft_options(s.cached_traffic()),
                             value=s.selected, placeholder="Search by callsign, airline or type…",
                             className="dd search-wide"),
                html.Button("Show on radar", id="tr-show", className="btn secondary"),
            ]),
            html.Div(HINT, id="tr-msg", className="hint"),
        ]),

        html.Section(className="card", children=[
            html.Div(className="card-title-row", children=[
                html.H2("Selected aircraft details"), html.Span(id="tr-updated", className="hint")]),
            html.Div(id="tr-details", children=placeholder("Select an aircraft above or in the table below.")),
        ]),

        html.Section(className="card", children=[
            html.Div(className="card-title-row", children=[
                html.H2("All aircraft in Simulation"), html.Span(id="tr-count", className="hint")]),
            html.Div(id="tr-table", className="table-wrap"),
        ]),

        dcc.Interval(id="tr-tick", interval=REFRESH_MS),
    ])

def _intro() -> str:
    default_intro = "The aircraft in the simulation - search, inspect and show them on the radar."
    try:
        info = json.loads(Path(generate_live_scenario.INFO_OUTPUT_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_intro
    return (f"All the details of the aircraft in the simulation. The traffic was laoded live at "
            f"{info['utc']} UTC ({info['date']}) around Budapest, within {info['radius_nm']} NM. "
            f"Search, inspect and show aircraft on the radar!")


# Details of one aircraft
def _angle_diff(a, b) -> float:
    return abs((a - b + 180) % 360 - 180)


def _targets(a: dict) -> dict:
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
        "hdg_moving": sel_hdg is not None and _angle_diff(sel_hdg, a["hdg"]) > 2,
        "spd": spd, "spd_moving": spd_moving,
    }


def details(a: dict, highlighted: bool):
    cs = a["callsign"]
    info = airline_info(cs)
    vs_txt, vs_word = vertical(a.get("vs_fpm"))
    dist, brg = distance_bearing(a["lat"], a["lon"])
    t = _targets(a)

    airline = (f"{info['name']} ({info['icao']}) - radio name “{info['telephony']}”" if info["known"]
               else f"{info['icao'] or cs}: airline not in the database - the radio callsign is spelled out")
    badges = [html.Span(a["type"], className="badge")] if a.get("type") else []
    if a.get("in_conflict"):
        badges.append(html.Span("⚠ in conflict", className="badge warn"))
    if highlighted:
        badges.append(html.Span("◆ highlighted on radar", className="badge info"))

    speeds = (f"TAS {a['tas_kts']} kt · GS {a['gs_kts']} kt · M{a['mach']:.2f}")
    moving = lambda flag: "moving" if flag else ""   # noqa: E731 - tile style while not reached yet

    return html.Div([
        html.Div(className="ac-head", children=[
            html.Div([
                html.Div(cs, className="ac-callsign"),
                html.Div(spoken_callsign(cs), className="ac-spoken"),
                html.Div(airline, className="ac-airline" + ("" if info["known"] else " warn-text")),
            ]),
            html.Div(badges, className="badges"),
        ]),

        html.H3("Now"),
        html.Div(className="tiles", children=[
            tile("Flight level", fmt_fl(a["alt_ft"]), fmt_ft(a["alt_ft"])),
            tile("Vertical", vs_txt, vs_word),
            tile("Heading", f"{a['hdg']:03d}°", f"track {a['trk']:03d}°"),
            tile("Speed (CAS)", f"{a['spd_kts']} kt", speeds),
        ]),

        html.H3("Autopilot targets – what the instructions set"),
        html.Div(className="tiles", children=[
            tile("Target level", t["alt"], "→ on the way" if t["alt_moving"] else "reached", moving(t["alt_moving"])),
            tile("Target heading", t["hdg"], "→ turning" if t["hdg_moving"] else "reached", moving(t["hdg_moving"])),
            tile("Target speed", t["spd"], "→ changing" if t["spd_moving"] else "reached", moving(t["spd_moving"])),
            tile("Position", f"{a['lat']:.3f}, {a['lon']:.3f}", f"{dist:.0f} NM · {brg:03d}° from LHBP"),
        ]),
    ])


def table(traffic: list[dict], selected: str | None):
    head = html.Tr([html.Th(h) for h in
                    ["Callsign", "Radio callsign", "Type", "Level", "Vertical", "HDG", "CAS", "Target", "From LHBP"]])
    rows = []
    for a in sorted(traffic, key=lambda a: a["callsign"]):
        t = _targets(a) if "sel_alt_ft" in a else {}
        target = " ".join(x for x in [
            f"→{t['alt']}" if t.get("alt_moving") else "",
            f"→{t['hdg']}" if t.get("hdg_moving") else "",
            f"→{t['spd']}" if t.get("spd_moving") else ""] if x)
        dist, brg = distance_bearing(a["lat"], a["lon"])
        cls = " ".join(c for c in ["selected" if a["callsign"] == selected else "",
                                   "conflict" if a.get("in_conflict") else ""] if c)
        rows.append(html.Tr(id={"type": "tr-row", "index": a["callsign"]}, className=cls, n_clicks=0, children=[
            html.Td(a["callsign"], className="mono strong"),
            html.Td(spoken_callsign(a["callsign"])),
            html.Td(a.get("type", "–")),
            html.Td(fmt_fl(a["alt_ft"]), className="mono"),
            html.Td(vertical(a.get("vs_fpm"))[0], className="mono"),
            html.Td(f"{a['hdg']:03d}°", className="mono"),
            html.Td(f"{a['spd_kts']} kt", className="mono"),
            html.Td(target or "–", className="mono accent"),
            html.Td(f"{dist:.0f} NM · {brg:03d}°", className="mono"),
        ]))
    return html.Table(className="traffic-table", children=[html.Thead(head), html.Tbody(rows)])


# Callbacks
_last_options: list = []


@callback(Output("tr-msg", "children"),
          Input("tr-search", "value"), Input("tr-show", "n_clicks"), prevent_initial_call=True)
def select(cs, _):
    """Selection: remembered for all pages, highlighted and centred on the radar."""
    s = get_session()
    if not cs:
        s.select(None)
        return HINT
    if s.select(cs, pan=True):
        s.log(f"Selected {cs} – highlighted on the radar")
        return f"◆ {cs} is highlighted in light blue and centred on the radar."
    return "Could not reach BlueSky (is the command_receiver plugin running?)."


@callback(Output("tr-search", "value"),
          Input({"type": "tr-row", "index": ALL}, "n_clicks"), prevent_initial_call=True)
def row_click(clicks):
    """A click on a table row selects that aircraft (fires the select callback above)."""
    if not ctx.triggered_id or not ctx.triggered or not ctx.triggered[0]["value"]:
        raise PreventUpdate      # the table was re-rendered, nothing was clicked
    return ctx.triggered_id["index"]


@callback(Output("tr-search", "options"), Output("tr-details", "children"), Output("tr-table", "children"),
          Output("tr-updated", "children"), Output("tr-count", "children"),
          Input("tr-tick", "n_intervals"), Input("tr-search", "value"))
def refresh(_, cs):
    """Live data: the dropdown options (only when the traffic changed), details and table."""
    global _last_options
    s = get_session()
    traffic = s.traffic(max_age_s=1.0)
    if traffic is None:
        return (no_update, placeholder("BlueSky is not reachable - is the simulator running?", "error"),
                "", "simulator offline", "")

    options = aircraft_options(traffic)
    options_out = options if options != _last_options else no_update
    _last_options = options

    a = next((x for x in traffic if x["callsign"] == cs), None)
    if a:
        info = details(a, highlighted=(cs == s.selected))
    elif cs:
        info = placeholder(f"{cs} has left the simulation.", "error")
    else:
        info = placeholder("Select an aircraft above or in the table below.")
    return options_out, info, table(traffic, cs), f"live · {datetime.now():%H:%M:%S}", f"{len(traffic)} aircraft"
