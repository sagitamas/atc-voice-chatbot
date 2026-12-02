"""
push to talk pilot page: you are the pilot, the pseudo-controller answers
"""
import time
from datetime import datetime
import dash
from dash import Input, Output, State, callback, dcc, html, ctx, html, ALL
from dash.exceptions import PreventUpdate
from ui.components import STATUS_COLORS, page_header, placeholder, target_view, autopilot_targets, fmt_fl, vertical
from ui.controls import audio_output_control, model_dropdown, register_voice_callbacks
from ui.state import get_session
from phraseology import spoken_callsign
from voices import voice_for

dash.register_page(__name__, path="/push-to-talk", name="Push-to-talk to pilot",
                   title="Push-to-talk to pilot - ATC pilot simulator", order=2)

READY = "Ready - hold Space (or the button) and speak; release to transmit."

def layout(**_):
    s = get_session()
    return html.Div([
        page_header("Push-to-talk to pilot", "You are the controller: you speak to the virtual pseudo-pilot by voice. Hold "
                                            " space while you speak and release it to transmit.\n"
                                            "Example instructions: \n\n"
                                            "• [callsign] climb to flight level [value]\n"
                                            "• [callsign] turn lef/rigth heading [value]\n"
                                            "• [callsign] reduce/increase speed [value] knots\n"
                                            ),
        html.Div(className="grid-2", children=[
            html.Div(className="col", children=[
                html.Section(className="card ptt-card", children=[
                    html.H2("Transmit"),
                    html.Div(id="ptt-button", className="ptt-button", role="button", tabIndex="-1", **{"data-ptt": "ptt"},
                             children=[
                                 html.Div("🎙", className="ptt-icon"),
                                 html.Div(className="ptt-label", children=[
                                     html.Span("HOLD SPACE TO TALK", className="idle"),
                                     html.Span("● TRANSMITTING - release to send", className="on"),
                                     html.Span("PROCESSING…", className="busy"),
                                 ]),
                                 html.Div("or hold this button", className="ptt-sub"),
                             ]),
                    html.Div(READY, id="ptt-status", className="hint ptt-status"),
                ]),
                html.Section(className="card", children=[
                    html.H2("Settings"),
                    html.Div(className="row", children=[html.Span("Speech model:", className="label"),
                                                        model_dropdown("ptt")]),
                    dcc.Checklist(id="ptt-opts", inline=True, className="opts ptt-opts", value=["tts", "exec"],
                                  options=[{"label": "Read aloud (TTS)", "value": "tts"},
                                           {"label": "Execute in BlueSky", "value": "exec"}]),
                    audio_output_control("ptt"),
                ]),
            ]),
            html.Div(className="col", children=[
                html.Section(className="card response-card", children=[
                    html.H2("Last exchange"),
                    html.Div(id="ptt-last", children=last_view(s.radio_log[0] if s.radio_log else None)),
                ]),
                html.Section(className="card", children=[
                    html.H2("Recently selected aircraft"),
                    html.Div(id="ppt-recent-selected-aircraft-list", children=recent_selected_aircraft_view(s.recent_selected_aircraft)),
                ]),
            ]),
        ]),
        html.Section(className="card", children=[
            html.Div(className="card-title-row", children=[
                html.H2("Radio log"),
                html.Button("Clear", id="ptt-clear", className="btn secondary small"),
            ]),
            html.Div(id="ptt-log", children=radio_log_view(s.radio_log)),
        ]),
        dcc.Store(id="ptt-down"), # set by app.js when Space / the button is pressed
        dcc.Store(id="ptt-up"), # and released
        dcc.Interval(id="ptt-tick", interval=1000)
    ])


# Views
def _commands(e: dict) -> str:
    return "; ".join(e.get("executed") or []) or "-"


def last_view(e: dict | None):
    if not e:
        return placeholder("Nothing transmitted yet.")
    status = e.get("status")
    return html.Div([
        html.Div(className="ex-line", children=[html.Span("ATC", className="who atc"),
                                                html.Span(e["transcript"] or "(no transcript)", className="said")]),
        html.Div(e["target"], className=e["target_cls"]),
        html.Div(className="ex-line", children=[
            html.Span("PILOT", className="who pilot"),
            html.Span(e.get("readback") or e.get("error") or "(no answer)",
                      className="said readback-text" if e.get("readback") else "said error-text"),
        ]),
        html.Div(className="ex-meta", children=[
            html.Span(status or "no answer", className="status-chip",
                      style={"color": STATUS_COLORS.get(status, "#8b98a8")}),
            html.Span(f"Sent to BlueSky: {_commands(e)}"),
            html.Span(e["timing"]),
        ]),
        html.Div(id="ptt-selected-aircraft-live", children=selected_aircraft_live_view(e)),
        html.Div(e["timing"], className="ex-meta")
    ])


def radio_log_view(log: list[dict]):
    if not log:
        return placeholder("The exchanges will appear here (newest first).")
    rows = []
    for e in log:
        status = e.get("status")
        rows.append(html.Div(className="log-entry", children=[
            html.Span(e["time"], className="log-time"),
            html.Div(className="log-body", children=[
                html.Div([html.Span("ATC ", className="who atc"), e["transcript"] or "(no transcript)"]),
                html.Div([html.Span("PILOT ", className="who pilot"),
                          e.get("readback") or html.Span(e.get("error") or "(no answer)", className="error-text"),
                          html.Span(f"  [{status}]" if status else "", style={"color": STATUS_COLORS.get(status)}),
                          html.Span(f"  → {e['callsign']}: {_commands(e)}" if e.get("callsign") else "",
                                    className="muted")]),
            ]),
        ]))
    return rows

def selected_aircraft_live_view(e: dict | None):
    """The addressed aircraft's live state, values still moving to their target are highlighted."""
    if not e or not e.get("callsign"):
        return None
    aircraft = get_session().aircraft(e["callsign"])
    if aircraft is None:
        return html.Div(f"{e['callsign']} is no longer in the simulation.", className="live muted")
    t = autopilot_targets(aircraft)

    def item(value, moving, target):
        return html.Span(className="live-item moving" if moving else "live-item", children=[
            value, html.Span(f" → {target}", className="live-target") if moving else ""])

    return html.Div(className="live", children=[
        html.Span("NOW", className="who live-who"),
        item(fmt_fl(aircraft["alt_ft"]), t["alt_moving"], t["alt"]),
        item(f"HDG {aircraft['hdg']:03d}°", t["hdg_moving"], t["hdg"]),
        item(f"{aircraft['spd_kts']} kt", t["spd_moving"], t["spd"]),
        html.Span(vertical(aircraft.get("vs_fpm"))[0], className="live-item"),
    ])

def recent_selected_aircraft_view(callsigns: list[str]):
    """The last aircraft displayed with the callsigns and the spoken form"""
    if not callsigns:
        return placeholder("Select aircraft on the Traffic page(the last 7 appear here)")
    session = get_session()
    traffic = session.cached_traffic()
    live = {aircraft["callsign"] for aircraft in traffic} if traffic is not None else None
    head = html.Tr([html.Th("Callsign"), html.Th("Radio format")])
    rows = []
    for callsign in callsigns:
        cls = " ".join(c for c in ["selected" if callsign == session.selected else "", "muted" if live is not None and callsign not in live else ""] if c)
        rows.append(html.Tr(id={"type": "ptt-recent-selected-aircraft-row", "index": callsign}, n_clicks=0, className=cls, children=[html.Td(callsign, className="mono strong"), html.Td(spoken_callsign(callsign))]))
    return html.Table(className="traffic-table", children=[html.Thead(head), html.Tbody(rows)])
    


# Callbacks
register_voice_callbacks("ptt", status_id="ptt-status")


@callback(Output("ptt-status", "children"), Output("ptt-button", "className"),
          Input("ptt-down", "data"), prevent_initial_call=True)
def ptt_down(data):
    """Space / button pressed: start recording (unless busy)."""
    reason = get_session().ptt_start((data or {}).get("seq", 0))
    if reason == "":
        raise PreventUpdate  # its release already arrived: nothing to record
    if reason:
        return reason, "ptt-button refused"
    return "● Transmitting… release Space to send.", "ptt-button on"


@callback(Output("ptt-status", "children", allow_duplicate=True),
          Output("ptt-last", "children"), Output("ptt-log", "children"),
          Input("ptt-up", "data"),
          State("ptt-model", "value"), State("ptt-opts", "value"),
          running=[(Output("ptt-button", "className"), "ptt-button busy", "ptt-button")],
          prevent_initial_call=True)
def ptt_up(data, model_key, opts):
    """Space / button released: stop recording, then transcript -> pilot -> readback + command."""
    t0 = time.perf_counter() # end of the transmission: the start of the end-to-end time (logs/tts.jsonl)
    s = get_session()
    opts = opts or []
    recording = s.ptt_stop((data or {}).get("seq", 0))
    if recording is None:
        raise PreventUpdate # this press did not start a recording (it was refused)
    wav, dur = recording

    entry = {"time": datetime.now().strftime("%H:%M:%S"), "transcript": "", "callsign": None,
             "target": "Addressed: -", "target_cls": "target muted", "status": None, "readback": "",
             "executed": [], "error": None, "timing": ""}
    t = _transcribe(s, wav, dur, model_key, entry)
    if t is not None:
        _ask_pilot(s, t, entry, opts, t0)
    if entry["callsign"]:
        s.selected = entry["callsign"]
    s.add_exchange(entry)
    status = READY if t is not None else f"Not transmitted: {entry['error']}"
    return status, last_view(entry), radio_log_view(s.radio_log)


def _transcribe(s, wav: bytes, dur: float, model_key: str, entry: dict):
    """Step 1: the transcript (None if there is none - the reason goes into entry['error'])."""
    t = s.transcribe_recording(wav, dur, model_key)
    entry["timing"] = f"{dur:.1f} s audio · STT {t.latency_ms} ms"
    if t.error or not t.text:
        entry["error"] = t.error or "Empty transcript"
        s.log(f"[PTT] {entry['error']}")
        return None
    entry["transcript"] = t.text
    s.log(f"[PTT] ATC: {t.text}  (STT {t.latency_ms} ms)")
    return t


def _ask_pilot(s, t, entry: dict, opts, t0: float | None = None):
    """Step 2: addressee -> LLM pilot -> command; the readback is played in the background."""
    with s.lock:
        r = s.app.handle(t.text, execute="exec" in opts, transcript=t, intentional_error=s.intentional_error_settings())
    if r.get("intentional_error"):
        s.record_intentional_error(r)
    entry["target"], entry["target_cls"], _, method = target_view(r)
    entry["callsign"], entry["executed"] = r.get("callsign"), r["executed"]
    if r.get("callsign"):
        s.log(f"[PTT] Addressed: {r['callsign']} ({method})")
    resp = r.get("response")
    if not resp:
        entry["error"] = r.get("error")
        s.log(f"[PTT] No answer: {r.get('error')}")
        return
    entry.update(status=resp["status"] if resp["readback"] else None, readback=resp["readback"], error=resp.get("error"))
    entry["timing"] += f" · pilot {resp['latency_ms']} ms"
    s.log(f"[PTT] Pilot: {resp['readback']}  [{resp['status']}]"
          + (f"  BlueSky: {'; '.join(r['executed'])}" if r["executed"] else ""))
    tts_text = (r.get("output") or {}).get("tts_text")
    if "tts" in opts and tts_text:
        s.speak_in_background(tts_text, voice_for("pilot", r.get("callsign")), t0=t0)


@callback(Output("ptt-log", "children", allow_duplicate=True), Output("ptt-last", "children", allow_duplicate=True),
          Input("ptt-clear", "n_clicks"), prevent_initial_call=True)
def clear_log(_):
    get_session().radio_log.clear()
    return radio_log_view([]), last_view(None)

@callback(Output("ptt-selected-aircraft-live", "children"), Input("ptt-tick", "n_intervals"))
def live(_):
    s = get_session()
    return selected_aircraft_live_view(s.radio_log[0] if s.radio_log else None)

@callback(Output("ppt-recent-selected-aircraft-list", "children"),
          Input({"type": "ptt-recent-selected-aircraft-row", "index": ALL}, "n_clicks"),
          prevent_initial_call=True)
def recent_row_click(clicks):
    """Click on a recent aircraft: highlight it on the radar and centre the view on it."""
    if not ctx.triggered_id or not ctx.triggered or not ctx.triggered[0]["value"]:
        raise PreventUpdate # the list was re-rendered, nothing was clicked
    s = get_session()
    callsign = ctx.triggered_id["index"]
    s.selected = callsign # stays in sync with the Traffic page
    s.app.highlight(callsign, pan=True)
    s.log(f"Selected {callsign} from the recent list - highlighted on the radar")
    return recent_selected_aircraft_view(s.recent_selected_aircraft)
