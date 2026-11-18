"""
AI ↔ AI radio: select aircraft, and the AI pilots and the AI controllers talk to each other by themselves.
"""

from datetime import datetime

import dash
from dash import ALL, Input, Output, State, callback, ctx, dcc, html
from dash.exceptions import PreventUpdate

import config
import sectors as S
from phraseology import airline_info
from ui.components import page_header, placeholder
from ui.state import get_session

dash.register_page(__name__, path="/traffic-simulation", name="Traffic simulation",
                   title="Traffic simulation - ATC pilot simulator", order=5)
SPEEDS = [1, 2, 4, 8]
HINT = (f"Pick an aircraft that crosses a border soon (sorted by time to the next sector). The controller "
        f"hands it over about {config.HANDOVER_LEAD_S} s before the border.")

def layout(**_):
    s = get_session()
    s.radio # join the bus (heartbeat with the AI traffic)
    return html.Div([
        page_header("Traffic", "Pseudo-pilots and Pseudo-controllers talk by themselves: check-in, handover "
                                  "before the sector border, check-in with the next sector."),
        html.Div(className="grid-2", children=[
            html.Div(className="col", children=[
                html.Section(className="card", children=[
                    html.H2("Add aircraft"),
                    html.Div(className="row", children=[
                        dcc.Dropdown(id="ai-add", placeholder="Aircraft (soonest border first)…",
                                     className="dd search-wide"),
                        html.Button("Fly as AI", id="ai-add-btn", className="btn primary"),
                    ]),
                    html.Div(HINT, id="ai-msg", className="hint"),
                ]),
                html.Section(className="card", children=[
                    html.H2("Simulation & radio"),
                    html.Div(className="row", children=[
                        html.Span("Simulation speed:", className="label"),
                        dcc.Dropdown(id="ai-speed", value=s.sim_speed, clearable=False, searchable=False,
                                     className="dd speed",
                                     options=[{"label": f"× {x}" + (" (real time)" if x == 1 else ""), "value": x}
                                              for x in SPEEDS]),
                    ]),
                    dcc.Checklist(id="ai-listen", className="opts ptt-opts", value=["listen"] if s.ai_listen else [],
                                  options=[{"label": "Listen: read the AI radio aloud (TTS)", "value": "listen"}]),
                    html.Div(id="ai-engines", className="hint"),
                ]),
            ]),
            html.Div(className="col", children=[
                html.Section(className="card", children=[
                    html.Div(className="card-title-row", children=[
                        html.H2("Simulated aircraft"), html.Span(id="ai-updated", className="hint")]),
                    html.Div(id="ai-table", className="table-wrap"),
                ]),
            ]),
        ]),
        html.Section(className="card", children=[
            html.H2("Radio - the simulated traffic's transmissions (newest first)"),
            html.Div(id="ai-radio", className="monitor"),
        ]),
        dcc.Interval(id="ai-tick", interval=2000),
    ])

# Helpers
def _mmss(seconds) -> str:
    return "–" if seconds is None else f"{int(seconds) // 60}:{int(seconds) % 60:02d}"

def _border(a: dict) -> tuple[int | None, dict | None, dict | None]:
    """(seconds to the next border, the next sector, the current sector)."""
    t, nxt = S.predict_exit(a)
    return t, nxt, S.sector_at(a["lat"], a["lon"])

def _options(traffic: list[dict]) -> list[dict]:
    """Aircraft inside a sector, the soonest border first."""
    rows = []
    for a in traffic:
        t, nxt, here = _border(a)
        if here is None:
            continue
        name = airline_info(a["callsign"])["telephony"] or ""
        where = f"{here['name']} → {nxt['name'] if nxt else 'out'} in {_mmss(t)}" if t is not None else f"{here['name']}"
        rows.append((t if t is not None else 10 ** 6, {"label": f"{a['callsign']}  ·  {name}  ·  {where}",
                                                       "value": a["callsign"]}))
    return [o for _, o in sorted(rows, key=lambda r: r[0])]

def _engine_state(s) -> tuple[dict, dict]:
    """(pilot engine radio state per aircraft, controller ownership per aircraft) from the heartbeats."""
    radios, owned = {}, {}
    for m in s.radio.online("pilot_engine"):
        radios.update(m["data"].get("ai_radios") or {})
    for m in s.radio.online("controller_engine"):
        owned.update(m["data"].get("owned") or {})
    return radios, owned

def _status_text(cs: str, radios: dict, owned: dict) -> tuple[str, str]:
    r, o = radios.get(cs), owned.get(cs)
    if r is None:
        return "waiting for the pilot engine…", "muted"
    if r["checked_in"] and o and o["handed_over"]:
        return "handed over - reading back", "accent"
    if r["checked_in"]:
        return f"✓ with {r['unit']}", "ok-text"
    if r["checkin_due"]:
        return f"check-in with {r['unit']} due (when in its sector)", "warn-text"
    return "–", "muted"

def _table(s, traffic: list[dict]):
    if not s.ai_tracked:
        return placeholder("No AI traffic yet - add an aircraft on the left.")
    radios, owned = _engine_state(s)
    by_cs = {a["callsign"]: a for a in traffic}
    head = html.Tr([html.Th(h) for h in ["Callsign", "Sector", "Tuned", "Status", "Next border", ""]])
    rows = []
    for cs in sorted(s.ai_tracked):
        a = by_cs.get(cs)
        if a is None:
            rows.append(html.Tr([html.Td(cs, className="mono strong"), html.Td("left the simulation", colSpan=4),
                                 html.Td(_remove(cs))]))
            continue
        t, nxt, here = _border(a)
        r = radios.get(cs) or {}
        status, cls = _status_text(cs, radios, owned)
        rows.append(html.Tr([
            html.Td(cs, className="mono strong"),
            html.Td(here["name"] if here else "outside"),
            html.Td(f"{r['unit']} {r['freq']}" if r else "–", className="mono"),
            html.Td(status, className=cls),
            html.Td(f"→ {nxt['name'] if nxt else 'out'} in {_mmss(t)}" if t is not None else "–", className="mono"),
            html.Td(_remove(cs)),
        ]))
    return html.Table(className="traffic-table", children=[html.Thead(head), html.Tbody(rows)])

def _remove(cs: str):
    return html.Button("✕", id={"type": "ai-remove", "index": cs}, className="btn secondary small",
                       title="Stop flying it as AI")

def _radio_feed(s):
    rows = [m for m in reversed(s.radio.history) if m["type"] == "transmission" and s.involves_ai(m)][:60]
    if not rows:
        return placeholder("The AI traffic's radio will appear here.")
    out = []
    for m in rows:
        atc = m["from"]["role"] == "controller"
        intent = (m.get("data") or {}).get("intent") or ((m.get("data") or {}).get("result") or {}).get("intent")
        out.append(html.Div(className="log-entry", children=[
            html.Span(m["ts"][11:19], className="log-time"),
            html.Span(m["freq"], className="log-time"),
            html.Div(className="log-body", children=[html.Div([
                html.Span("ATC " if atc else "PILOT ", className="who atc" if atc else "who pilot"),
                html.Span(f"{m['from']['station']}: ", className="muted"), m["text"],
                html.Span(f"  [{intent}]" if intent else "", className="accent")])]),
        ]))
    return out

# Callbacks
_last = {"options": None}

@callback(Output("ai-add", "options"), Output("ai-table", "children"), Output("ai-radio", "children"),
          Output("ai-engines", "children"), Output("ai-updated", "children"),
          Input("ai-tick", "n_intervals"))
def refresh(_):
    s = get_session()
    traffic = s.traffic(max_age_s=1.5)
    if traffic is None:
        return dash.no_update, placeholder("BlueSky is not reachable.", "error"), _radio_feed(s), "", ""
    options = _options(traffic)
    options_out = options if options != _last["options"] else dash.no_update
    _last["options"] = options
    engines = s.engines_online()
    missing = [n for n, ok in (("pilot engine", engines["pilot"]), ("controller engine", engines["controller"])) if not ok]
    note = (f"⚠ Not running: {', '.join(missing)} – nobody will talk." if missing
            else "Pilot and controller engines online.")
    return options_out, _table(s, traffic), _radio_feed(s), note, f"live · {datetime.now():%H:%M:%S}"

@callback(Output("ai-msg", "children"), Input("ai-add-btn", "n_clicks"), State("ai-add", "value"),
          prevent_initial_call=True)
def add(_, cs):
    if not cs:
        raise PreventUpdate
    s = get_session()
    s.ai_tracked.add(cs)
    s.log(f"[Traffic] {cs} is flown by automatically")
    return f"{cs} added - the pseudo-pilot checks in within a few seconds."

@callback(Output("ai-msg", "children", allow_duplicate=True),
          Input({"type": "ai-remove", "index": ALL}, "n_clicks"), prevent_initial_call=True)
def remove(clicks):
    if not ctx.triggered_id or not ctx.triggered or not ctx.triggered[0]["value"]:
        raise PreventUpdate # the table was re-rendered, nothing was clicked
    cs = ctx.triggered_id["index"]
    get_session().ai_tracked.discard(cs)
    return f"{cs} removed from the AI traffic."

@callback(Output("ai-msg", "children", allow_duplicate=True), Input("ai-speed", "value"), prevent_initial_call=True)
def speed(factor):
    ok = get_session().set_sim_speed(float(factor))
    return f"Simulation speed × {factor:g}." if ok else "Could not reach BlueSky (command_receiver)."

@callback(Output("ai-msg", "children", allow_duplicate=True), Input("ai-listen", "value"), prevent_initial_call=True)
def listen(value):
    s = get_session()
    s.ai_listen = "listen" in (value or [])
    return "Listening to the simulated radio." if s.ai_listen else "Not listening."
