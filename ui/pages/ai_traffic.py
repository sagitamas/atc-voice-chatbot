"""
Pseudo pilot and pseudo controller communication: they talk to each other automatically.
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
from ui.components import freq_badge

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
                        html.Button("Start simulation", id="ai-add-btn", className="btn primary"),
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

def _options(traffic: list[dict], speed: float) -> list[dict]:
    """Aircraft inside a sector, the soonest handover first. Too-late ones are listed but disabled."""
    min_start = config.CHECKIN_WINDOW_S * speed # real seconds -> simulated seconds
    rows = []
    for a in traffic:
        t, nxt, here = _border(a)
        if here is None:
            continue
        name = airline_info(a["callsign"])["telephony"] or ""
        start = t - config.HANDOVER_LEAD_S if t is not None and nxt is not None else None
        too_late = start is not None and start < min_start
        if start is None:
            where, key = f"{here['name']} · no handover within 15 min", 10 ** 6
        elif too_late:
            where, key = f"{here['name']} → {nxt['name']} · too late (border in {_mmss(t / speed)})", 10 ** 5 + start
        else:
            where, key = f"{here['name']} → {nxt['name']} · handover in {_mmss(start / speed)}", start
        rows.append((key, {"label": f"{a['callsign']}  ·  {name}  ·  {where}",
                           "value": a["callsign"], "disabled": too_late}))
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
    blocks = []
    for cs in sorted(s.ai_tracked):
        a = by_cs.get(cs)
        if a is None:
            blocks.append(_ac_block(cs, [("Status", html.Span("left the simulation", className="muted"))]))
            continue
        t, nxt, here = _border(a)
        r = radios.get(cs) or {}
        status, cls = _status_text(cs, radios, owned)
        blocks.append(_ac_block(cs, [
            ("Sector", here["name"] if here else "outside the sectors"),
            ("Tuned", freq_badge(r["freq"], f"{r['unit']} {r['freq']}") if r else "-"),
            ("Status", html.Span(status, className=cls)),
            ("Next border", html.Span(f"→ {nxt['name'] if nxt else 'out'} in {_mmss(t)}" if t is not None else "-",
                                      className="mono")),
        ]))
    return blocks

def _ac_block(cs: str, fields: list[tuple[str, object]]):
    """One simulated aircraft: callsign + remove button, then one 'label  value' line per field."""
    return html.Div(className="ac-block", children=[
        html.Div(className="ac-block-head", children=[html.Span(cs, className="mono strong"), _remove(cs)]),
        html.Table(className="ac-fields", children=html.Tbody([
            html.Tr([html.Td(label, className="ac-label"), html.Td(value)]) for label, value in fields
        ])),
    ])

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
            freq_badge(m["freq"]),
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
    options = _options(traffic, s.sim_speed)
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
    a = s.aircraft(cs)
    if a is not None:
        t, nxt, _ = _border(a)
        if t is not None and nxt is not None and t - config.HANDOVER_LEAD_S < config.CHECKIN_WINDOW_S * s.sim_speed:
            return f"{cs} is too close to the border - the check-in and the handover would overlap. Pick another one."
    s.ai_tracked.add(cs)
    s.log(f"[Traffic] {cs} is flown by automatically")
    return f"{cs} added - the pseudo-pilot checks in within a few seconds."

@callback(Output("ai-msg", "children", allow_duplicate=True),
          Input("ai-add", "value"), prevent_initial_call=True)
def show_selected(cs):
    """Picking an aircraft in the dropdown highlights it on the radar and centres the view on it."""
    if not cs:
        raise PreventUpdate # cleared: keep the last highlight
    s = get_session()
    if s.select(cs, pan=True):
        return f"◆ {cs} is highlighted and centred on the radar - press “Fly as AI” to add it."
    return "Could not reach BlueSky (is the command_receiver plugin running?)."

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
