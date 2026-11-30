"""
push to talk controller: you are the pilot, the pseudo-controller answers
"""

from datetime import datetime

import dash
from dash import Input, Output, State, callback, dcc, html
from dash.exceptions import PreventUpdate

import sectors as S
from callsign_resolver import resolve_callsign
from ui.components import page_header, placeholder
from ui.controls import audio_output_control, model_dropdown, register_voice_callbacks
from ui.state import get_session
from voices import voice_for

dash.register_page(__name__, path="/push-to-talk-controller", name="Push-to-talk to controller",
                   title="Push-to-talk to controller - ATC pilot simulator", order=4)

SOURCE = "Push-to-talk ATCO"
READY = "Ready - hold Space (or the button), say your callsign and message, release to transmit."
AUTO = "auto"
INTENT_LABELS = {"identified": "identified", "clearance": "clearance", "unable": "unable",
                 "say_again": "say again", "handover": "handover", "readback_correct": "readback correct",
                 "readback_wrong": "readback wrong", "acknowledge": "acknowledged", "radio_check": "radio check"}


def layout(**_):
    s = get_session()
    return html.Div([
        page_header("Push-to-talk to ATCO",
                    "You are the pilot: on this page you talk to a virtual pseudo-controller. Hold Space "
                    "while you speak then release to transmit. Your aircraft is "
                    "recognised from the callsign you said.\n\n"
                    "Example calls:\n"
                    "• [sector control], [callsign], radio check\n"
                    "• [sector control], [callsign], flight level three six zero\n"
                    "• [sector control], [callsign], request climb flight level three eight zero\n"
                    "• [sector control], [callsign], request heading one two zero due weather"),
        html.Div(className="grid-2", children=[
            html.Div(className="col", children=[
                html.Section(className="card ptt-card", children=[
                    html.H2("Transmit"),
                    html.Div(id="pttc-button", className="ptt-button", role="button", tabIndex="-1",
                             **{"data-ptt": "pttc"}, children=[
                                 html.Div("🎙", className="ptt-icon"),
                                 html.Div(className="ptt-label", children=[
                                     html.Span("HOLD SPACE TO TALK", className="idle"),
                                     html.Span("● TRANSMITTING - release to send", className="on"),
                                     html.Span("WAITING FOR THE CONTROLLER…", className="busy"),
                                 ]),
                                 html.Div("you speak as the pilot - say your callsign", className="ptt-sub"),
                             ]),
                    html.Div(READY, id="pttc-status", className="hint ptt-status"),
                ]),
                html.Section(className="card", children=[
                    html.H2("Settings"),
                    html.Div(className="row", children=[html.Span("Speech model:", className="label"),
                                                        model_dropdown("pttc")]),
                    html.Div(className="row audio-row", children=[
                        html.Span("Frequency:", className="label"),
                        dcc.Dropdown(id="pttc-freq", options=frequency_options(), value=AUTO, clearable=False,
                                     searchable=False, className="dd model"),
                    ]),
                    dcc.Checklist(id="pttc-opts", inline=True, className="opts ptt-opts", value=["tts", "autopilot"],
                                  options=[{"label": "Read the controller aloud (TTS)", "value": "tts"},
                                           {"label": "Autopilot: fly the controller's clearances",
                                            "value": "autopilot"}]),
                    audio_output_control("pttc"),
                ]),
            ]),
            html.Div(className="col", children=[
                html.Section(className="card response-card", children=[
                    html.H2("Last exchange"),
                    html.Div(id="pttc-last", children=exchange_view(s.pttc_log[0] if s.pttc_log else None)),
                ]),
            ]),
        ]),
        html.Section(className="card", children=[
            html.Div(className="card-title-row", children=[
                html.H2("Radio log"),
                html.Button("Clear", id="pttc-clear", className="btn secondary small"),
            ]),
            html.Div(id="pttc-log", children=log_view(s.pttc_log)),
        ]),
        dcc.Store(id="pttc-down"), # set by app.js when Space / the button is pressed
        dcc.Store(id="pttc-up"), # and released
    ])


# Frequency and caller
def frequency_options() -> list[dict]:
    return [{"label": "Auto - the sector your aircraft is in", "value": AUTO}] + [
        {"label": f"{x['name']} - {x['callsign']} {x['frequency']}", "value": x["frequency"]}
        for x in S.own_sectors()]


def frequency_for(state: dict | None, choice: str) -> tuple[str | None, dict | None, str]:
    """(frequency, sector, explanation) for a transmission from this aircraft."""
    if choice and choice != AUTO:
        sec = S.by_frequency(choice)
        return choice, sec, f"you call {S.describe(sec)} (chosen)"
    if not state:
        return None, None, "your aircraft is not known"
    sec = S.sector_at(state["lat"], state["lon"])
    if sec is None:
        return None, None, "you are outside every sector - choose a frequency"
    if sec.get("role", "own") != "own":
        return sec["frequency"], sec, (f"you are in {S.describe(sec)} - a neighbour sector, "
                                       f"no pseudo-controller there (choose a Budapest frequency)")
    return sec["frequency"], sec, f"you are in sector {S.describe(sec)}"


def recognise_caller(text: str):
    """The aircraft speaking, from the callsign it says ('Budapest Control, Wizz Air 9655, …')."""
    traffic = get_session().traffic()
    if traffic is None:
        return None, None
    m = resolve_callsign(text, [a["callsign"] for a in traffic])
    return m.callsign, m


# Views
def _you(e: dict) -> str:
    if not e.get("callsign"):
        return "You: not recognised"
    return f"You: {e['callsign']} (recognised from your callsign)"


def exchange_view(e: dict | None):
    """The last exchange: your transmission, the controller's answer, the details."""
    if not e:
        return placeholder("Nothing transmitted yet.")
    answer = e.get("reply") or e.get("note") or e.get("error") or "(no answer)"
    if e.get("reply"):
        cls = "said readback-text"
    else:
        cls = "said error-text" if e.get("error") else "said muted"
    return html.Div([
        html.Div(className="ex-line", children=[html.Span("PILOT", className="who pilot"),
                                                html.Span(e["text"] or "(no transcript)", className="said")]),
        html.Div(className="ex-line", children=[html.Span("ATC", className="who atc"), html.Span(answer, className=cls)]),
        html.Div(className="ex-meta", children=[
            html.Span(INTENT_LABELS.get(e.get("intent"), e.get("intent") or "-"), className="status-chip accent"),
            html.Span(_you(e)),
            html.Span(f"{e['freq'] or '-'}  ·  {e.get('sector') or ''}"),
            html.Span(f"Autopilot: {'; '.join(e['executed']) or '-'}"),
            html.Span(e.get("timing", "")),
        ]),
    ])


def log_view(log: list[dict]):
    """A radio log of exchanges (newest first)."""
    if not log:
        return placeholder("The exchanges will appear here (newest first).")
    return [html.Div(className="log-entry", children=[
        html.Span(e["time"], className="log-time"),
        html.Div(className="log-body", children=[
            html.Div([html.Span("PILOT ", className="who pilot"),
                      html.Span(f"{e['callsign'] or '?'}: ", className="muted"), e["text"] or "(no transcript)"]),
            html.Div([html.Span("ATC ", className="who atc"),
                      e.get("reply") or html.Span(e.get("note") or e.get("error") or "(no answer)",
                                                   className="error-text" if e.get("error") else "muted"),
                      html.Span(f"  [{INTENT_LABELS.get(e.get('intent'), e.get('intent'))}]" if e.get("intent") else "",
                                className="accent"),
                      html.Span(f"  → autopilot: {'; '.join(e['executed'])}" if e["executed"] else "", className="muted")]),
        ]),
    ]) for e in log]


# Callbacks
register_voice_callbacks("pttc", status_id="pttc-status")


@callback(Output("pttc-status", "children", allow_duplicate=True), Output("pttc-button", "className"),
          Input("pttc-down", "data"), prevent_initial_call=True)
def ptt_down(data):
    """Space / button pressed: start recording (unless busy)."""
    reason = get_session().ptt_start((data or {}).get("seq", 0))
    if reason == "":
        raise PreventUpdate # its release already arrived: nothing to record
    if reason:
        return reason, "ptt-button refused"
    return "● Transmitting as the pilot… release Space to send.", "ptt-button on"


@callback(Output("pttc-status", "children", allow_duplicate=True),
          Output("pttc-last", "children"), Output("pttc-log", "children"),
          Input("pttc-up", "data"),
          State("pttc-model", "value"), State("pttc-freq", "value"), State("pttc-opts", "value"),
          running=[(Output("pttc-button", "className"), "ptt-button busy", "ptt-button")],
          prevent_initial_call=True)
def ptt_up(data, model_key, choice, opts):
    """Released: transcript -> your aircraft (from the callsign said) -> the controller's answer."""
    s = get_session()
    recording = s.ptt_stop((data or {}).get("seq", 0))
    if recording is None:
        raise PreventUpdate # this press did not start a recording (it was refused)
    wav, dur = recording
    t = s.transcribe_recording(wav, dur, model_key)
    if t.error or not t.text:
        return f"Not transmitted: {t.error or 'empty transcript'}", dash.no_update, dash.no_update

    callsign, match = recognise_caller(t.text)
    if callsign:
        s.select(callsign, pan=True) # show on the radar which aircraft you are
        s.log(f"[{SOURCE}] recognised {callsign}")
    entry = _ask_controller(s, t, callsign, choice, opts)
    status = READY if not entry.get("error") else f"⚠ {entry['error']}"
    return status, exchange_view(entry), log_view(s.pttc_log)


def _ask_controller(s, t, callsign: str | None, choice: str, opts) -> dict:
    """
    Your transmission as the pilot of `callsign` (None = not recognised): the frequency is chosen
    here, s.app.handle_as_pilot() sends it on the bus, waits for the controller's answer and flies
    the clearance ("autopilot" in opts); the answer is read aloud in the background ("tts" in opts).
    The exchange is added to the radio log and returned.
    """
    opts = opts or []
    freq, sec, note = frequency_for(s.aircraft(callsign), choice)
    entry = {"time": datetime.now().strftime("%H:%M:%S"), "text": t.text, "callsign": callsign,
             "freq": freq, "sector": sec["name"] if sec else None, "reply": "", "intent": None, "executed": [],
             "error": None, "note": None, "timing": f"STT {t.latency_ms} ms"}
    if not freq:
        entry["error"] = (f"No frequency: {note}." if callsign else
                          "Your callsign was not recognised - say it clearly (e.g. “Budapest Control, "
                          "Wizz Air nine six five five, …”) or choose a frequency.")
        s.add_exchange(entry, s.pttc_log)
        return entry
    if callsign:
        s.flying = callsign # announced on the bus: the pseudo-pilots leave it alone

    s.log(f"[{SOURCE}] {callsign or 'unknown station'} on {freq}: {t.text}")
    with s.lock:
        r = s.app.handle_as_pilot(t.text, callsign, freq, execute="autopilot" in opts, transcript=t)
    if not r["answered"]:
        entry["error"] = r["error"]
        s.add_exchange(entry, s.pttc_log)
        return entry

    entry.update(reply=r["reply"], intent=r.get("intent"), error=r.get("error"), executed=r["executed"])
    entry["timing"] += f" · controller {r.get('latency_ms', '?')} ms"
    if not entry["reply"] and not entry["error"]:
        entry["note"] = "(the controller says nothing - e.g. your readback was correct)"
    if "tts" in opts and r.get("tts_text"):
        s.speak_in_background(r["tts_text"], voice_for("controller", freq=freq))
    s.log(f"[{SOURCE}] ATC: {entry['reply'] or entry['note'] or entry['error']}"
          + (f"  autopilot: {'; '.join(entry['executed'])}" if entry["executed"] else ""))
    s.add_exchange(entry, s.pttc_log)
    return entry


@callback(Output("pttc-log", "children", allow_duplicate=True), Output("pttc-last", "children", allow_duplicate=True),
          Input("pttc-clear", "n_clicks"), prevent_initial_call=True)
def clear_log(_):
    get_session().pttc_log.clear()
    return log_view([]), exchange_view(None)
