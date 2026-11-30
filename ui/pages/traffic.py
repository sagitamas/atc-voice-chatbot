"""s
The aircraft in the simulation: search them (callsign, airline radio name or type), see
everything about the selected one, and show it on the radar (light-blue highlight + pan).
Updates live every 2 s.
"""

from datetime import datetime
import json
import dash
import generate_live_scenario
from llm_engine import validate_commands
from aircraft_limits import describe, limits_for
from dash import ALL, Input, Output, State, callback, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate
from pathlib import Path
from phraseology import airline_info, spoken_callsign
from ui.components import (aircraft_options, distance_bearing, fmt_fl, fmt_ft, page_header,
                           placeholder, tile, vertical, autopilot_targets)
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
            # Not inside tr-details: that is rebuilt every 2 s and would clear what is being typed
            html.Div(className="row set-targets", children=[
                html.Span("Set new targets:", className="label"),
                html.Span("Level FL", className="label"),
                dcc.Input(id="tr-set-fl", type="number", placeholder="FL", className="target-input"),
                html.Span("Heading", className="label"),
                dcc.Input(id="tr-set-hdg", type="number", placeholder="°", className="target-input"),
                html.Span("Speed kt", className="label"),
                dcc.Input(id="tr-set-spd", type="number", placeholder="kt", className="target-input"),
                html.Button("Apply", id="tr-set-apply", className="btn small"),
            ]),
            html.Div("Empty fields are not changed. The limits depend on the aircraft type (shown above).",
                     id="tr-set-msg", className="hint"),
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





def details(a: dict, highlighted: bool):
    cs = a["callsign"]
    info = airline_info(cs)
    vs_txt, vs_word = vertical(a.get("vs_fpm"))
    dist, brg = distance_bearing(a["lat"], a["lon"])
    t = autopilot_targets(a)
    lim = limits_for(a.get("type"))

    airline = (f"{info['name']} ({info['icao']}) - radio name “{info['telephony']}”" if info["known"]
               else f"{info['icao'] or cs}: airline not in the database - the radio callsign is spelled out")
    badges = [html.Span(a["type"], className="badge")] if a.get("type") else []
    if a.get("in_conflict"):
        badges.append(html.Span("⚠ in conflict", className="badge warn"))
    if highlighted:
        badges.append(html.Span("highlighted on radar", className="badge info"))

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
        html.Div(f"Limits of the type: {describe(lim)}", className="hint"),
        html.Div(className="tiles", children=[
            tile("Target level", t["alt"], "→ on the way" if t["alt_moving"] else "reached", moving(t["alt_moving"])),
            tile("Target heading", t["hdg"], "→ turning" if t["hdg_moving"] else "reached", moving(t["hdg_moving"])),
            tile("Target speed", t["spd"], "→ changing" if t["spd_moving"] else "reached", moving(t["spd_moving"])),
            tile("Position", f"{a['lat']:.3f}, {a['lon']:.3f}", f"{dist:.0f} NM · {brg:03d}° from LHBP"),
        ]),
    ])

def _placeholders(a: dict | None) -> tuple[str, str, str]:
    """The current autopilot targets, shown greyed out in the empty input fields."""
    if not a:
        return "FL", "°", "kt"
    t = autopilot_targets(a)
    return t["alt"], t["hdg"], t["spd"] # e.g. "FL360", "100°", "270 kt"


def table(traffic: list[dict], selected: str | None):
    head = html.Tr([html.Th(h) for h in
                    ["Callsign", "Radio callsign", "Type", "Level", "Vertical", "HDG", "CAS", "Target", "From LHBP"]])
    rows = []
    for a in sorted(traffic, key=lambda a: a["callsign"]):
        t = autopilot_targets(a) if "sel_alt_ft" in a else {}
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
          Output("tr-set-fl", "placeholder"), Output("tr-set-hdg", "placeholder"), Output("tr-set-spd", "placeholder"),
          Input("tr-tick", "n_intervals"), Input("tr-search", "value"))
def refresh(_, cs):
    """Live data: the dropdown options (only when the traffic changed), details and table."""
    global _last_options
    s = get_session()
    traffic = s.traffic(max_age_s=1.0)
    if traffic is None:
        return (no_update, placeholder("BlueSky is not reachable - is the simulator running?", "error"),
                "", "simulator offline", "", no_update, no_update, no_update)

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
    return (options_out, info, table(traffic, cs), f"live · {datetime.now():%H:%M:%S}", f"{len(traffic)} aircraft",
            *_placeholders(a))


@callback(Output("tr-set-msg", "children"),
          Output("tr-set-fl", "value"), Output("tr-set-hdg", "value"), Output("tr-set-spd", "value"),
          Input("tr-set-apply", "n_clicks"),
          Input("tr-set-fl", "n_submit"), Input("tr-set-hdg", "n_submit"), Input("tr-set-spd", "n_submit"),
          State("tr-search", "value"),
          State("tr-set-fl", "value"), State("tr-set-hdg", "value"), State("tr-set-spd", "value"),
          prevent_initial_call=True)
def set_targets(_, __, ___, ____, cs, fl, hdg, spd):
    """Instructor: sets the autopilot targets of the selected aircraft directly in BlueSky (not over the radio)."""
    keep = (no_update, no_update, no_update) # leave the fields as they are (so the values can be corrected)
    if not cs:
        return "Select an aircraft first.", *keep
    alt = fl * 100 if fl is not None and fl < 1000 else fl # FL 360 -> 36000 ft (a value in feet is kept)
    wanted = [{"type": t, "value": v} for t, v in (("ALT", alt), ("HDG", hdg), ("SPD", spd)) if v is not None]
    if not wanted:
        return "Enter at least one value.", *keep

    warnings: list[str] = []
    lim = limits_for((get_session().aircraft(cs) or {}).get("type")) # the selected aircraft's type
    commands = validate_commands(wanted, {"ALT", "HDG", "SPD"}, warnings, limits=lim)
    if not commands:
        return f"Nothing sent - {'; '.join(warnings)}.", *keep
    sent = get_session().app.bluesky.execute(cs, commands)
    if not sent:
        return "Could not reach BlueSky (is the command_receiver plugin running?).", *keep

    get_session().log(f"[Instructor] {cs}: {'; '.join(sent)}")
    msg = f"✔ Sent to {cs}: {'; '.join(sent)}"
    if warnings:
        msg += f" - not sent: {'; '.join(warnings)}"
    return msg, None, None, None # clear the fields: the placeholders now show the new targets
