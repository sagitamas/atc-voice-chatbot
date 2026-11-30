"""
Instructor page: to hande intentional pilot errors.
"""
import dash
from dash import Input, Output, State, callback, ctx, dcc, html

from ui.components import aircraft_options, page_header, placeholder
from ui.state import get_session

dash.register_page(__name__, path="/instructor", name="Instructor",
                   title="Instructor", order=6)

ERROR_OPTIONS = [
    {"label": "Wrong value (read back and flown)", "value": "wrong_value"},
    {"label": "No reply", "value": "no_reply"},
    {"label": "Incomplete readback (combined instruction)", "value": "incomplete_readback"},
]
LABELS = {o["value"]: o["label"] for o in ERROR_OPTIONS}
RATE_OPTIONS = [{"label": f"{p} %", "value": p} for p in (0, 5, 10, 20, 30)]


def layout(**_):
    s = get_session()
    return html.Div([
        page_header("Instructor", "Deliberate pilot errors for the trainee to detect and correct. "
                                  "Keep this page out of the trainee's sight."),
        html.Div(className="grid-2", children=[
            html.Section(className="card", children=[
                html.H2("Error on the next reply"),
                html.Div(className="row", children=[
                    html.Span("Error:", className="label"),
                    dcc.Dropdown(id="instr-type", options=ERROR_OPTIONS, placeholder="Choose an error…")]),
                html.Div(className="row", children=[
                    html.Span("Aircraft:", className="label"),
                    dcc.Dropdown(id="instr-aircraft", options=aircraft_options(s.cached_traffic()),
                                 placeholder="Any aircraft")]),
                html.Div(className="row", children=[
                    html.Button("Set", id="instr-set", className="btn small"),
                    html.Button("Cancel", id="instr-cancel", className="btn secondary small")]),
                html.Div(pending_view(s), id="instr-pending", className="hint"),
            ]),
            html.Section(className="card", children=[
                html.H2("Random errors"),
                html.Div("Share of the replies that get an error of a random type and size. It stays until "
                         "changed; the reply right after an error is always correct.", className="hint"),
                html.Div(className="row", children=[
                    html.Span("Rate:", className="label"),
                    dcc.Dropdown(id="instr-rate", options=RATE_OPTIONS, value=round(s.error_rate * 100),
                                 clearable=False, searchable=False)]),
                html.Div(id="instr-rate-msg", className="hint"),
            ]),
        ]),
        html.Section(className="card", children=[
            html.H2("Injected errors"),
            html.Div(log_view(s.error_log), id="instr-log"),
        ]),
        dcc.Interval(id="instr-tick", interval=2000),
    ])


# Views
def pending_view(s) -> str:
    if not s.next_error:
        return "Nothing set."
    return (f"Set: {LABELS[s.next_error]} - {s.next_error_aircraft or 'any aircraft'}. "
            "Applied to the next reply it fits, then cleared.")


def log_view(log: list[dict]):
    if not log:
        return placeholder("No errors injected yet.")
    head = html.Tr([html.Th(h) for h in ("Time", "Aircraft", "Error", "Mode", "Instruction",
                                         "Correct readback", "Said instead")])
    rows = [html.Tr([html.Td(e["time"]), html.Td(e["callsign"]), html.Td(LABELS.get(e["type"], e["type"])),
                     html.Td(e["mode"]), html.Td(e["instruction"]), html.Td(e["original"]),
                     html.Td(e["erroneous"])]) for e in log]
    return html.Table([html.Thead(head), html.Tbody(rows)], className="table")


# Callbacks
@callback(Output("instr-pending", "children"), Output("instr-log", "children"), Input("instr-tick", "n_intervals"))
def refresh(_):
    """Keeps the set state and the log up to date (a forced error is cleared once it was applied)."""
    s = get_session()
    return pending_view(s), log_view(s.error_log)


@callback(Output("instr-pending", "children", allow_duplicate=True),
          Input("instr-set", "n_clicks"), Input("instr-cancel", "n_clicks"),
          State("instr-type", "value"), State("instr-aircraft", "value"), prevent_initial_call=True)
def set_error(_, __, etype, aircraft):
    s = get_session()
    if ctx.triggered_id == "instr-set" and etype:
        s.next_error, s.next_error_aircraft = etype, aircraft
    else:
        s.next_error = s.next_error_aircraft = None
    return pending_view(s)


@callback(Output("instr-rate-msg", "children"), Input("instr-rate", "value"))
def set_rate(percent):
    s = get_session()
    s.error_rate = (percent or 0) / 100
    return "Random errors are off." if not percent else f"About {percent} % of the replies get a random error."