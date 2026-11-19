"""
a multi-page Dash app
"""

import logging
import os
import sys
import threading
import webbrowser
from pathlib import Path

# Make the project root importable when started as "python ui/app.py"
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import dash  # noqa: E402
from dash import ALL, Dash, Input, Output, callback, ctx, dcc, html  # noqa: E402

from ui.state import get_session  # noqa: E402

HOST, PORT = "127.0.0.1", 8050
STATUS_MS = 4000


def build_layout():
    nav = [dcc.Link(page["name"], href=page["relative_path"], className="nav-link",
                    id={"type": "nav-link", "index": page["relative_path"]})
           for page in dash.page_registry.values()]
    return html.Div(className="shell", children=[
        html.Header(className="topbar", children=[
            html.Div(className="brand", children=[html.Span("✈", className="logo"),
                                                  html.Span("ATC pilot simulator")]),
            html.Nav(nav, className="nav"),
            html.Div(className="topbar-right", children=[
                html.Span("BlueSky …", id="sim-status", className="pill"),
                html.Span("Pilot …", id="pilot-status", className="pill",
                          title="The pilot engine (python -m engines.pilot)"),
                html.Span("ATC …", id="atc-status", className="pill",
                          title="The controller engine (python -m engines.controller)"),
                html.Button("Quit", id="quit", className="btn danger small"),
            ]),
        ]),
        html.Div(id="quit-msg", className="quit-msg"),
        html.Main(dash.page_container, className="page"),
        dcc.Location(id="url"),
        dcc.Interval(id="status-tick", interval=STATUS_MS),
    ])


@callback(Output({"type": "nav-link", "index": ALL}, "className"), Input("url", "pathname"))
def mark_active(pathname):
    """Highlights the navigation link of the current page."""
    return ["nav-link active" if o["id"]["index"] == pathname else "nav-link" for o in ctx.outputs_list]


@callback(Output("sim-status", "children"), Output("sim-status", "className"),
          Output("pilot-status", "children"), Output("pilot-status", "className"),
          Output("atc-status", "children"), Output("atc-status", "className"),
          Input("status-tick", "n_intervals"))
def sim_status(_):
    s = get_session()
    traffic = s.traffic(max_age_s=2.0)
    engines = s.engines_online()
    pilot = _pill("Pilot engine" if engines["pilot"] else "Pilot engine offline", engines["pilot"])
    return (*_pill("BlueSky offline" if traffic is None else f"BlueSky · {len(traffic)} aircraft", traffic is not None),
            *pilot,
            *_pill("ATC engine" if engines["controller"] else "ATC engine offline", engines["controller"]))


def _pill(text: str, ok: bool) -> tuple[str, str]:
    return f"● {text}", "pill ok" if ok else "pill error"


@callback(Output("quit-msg", "children"), Input("quit", "n_clicks"), prevent_initial_call=True)
def quit_app(_):
    s = get_session()

    def shutdown():
        if s.on_exit:
            s.on_exit()
        os._exit(0)
    threading.Timer(0.5, shutdown).start()
    return "Shutting down - you can close this tab."


def create_app() -> Dash:
    s = get_session()
    app = Dash(__name__, use_pages=True, title="ATC pilot simulator", update_title=None,
               suppress_callback_exceptions=True) # page components exist only on their page
    app.layout = build_layout()
    # Load the TTS voice at startup (takes a few seconds, but the first readback is then fast)
    threading.Thread(target=s.app.tts.preload, daemon=True, name="tts-preload").start()
    return app


def run(on_exit=None, open_browser: bool = True):
    """Starts the web UI and blocks. on_exit: called when the Quit button is pressed."""
    app = create_app()
    get_session().on_exit = on_exit
    # Hide Flask's per-request lines (the pages poll every few seconds)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    url = f"http://{HOST}:{PORT}"
    print(f"[Web UI] {url}   (Quit button in the page, or Ctrl+C here)")
    if open_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    app.run(host=HOST, port=PORT, debug=False)


if __name__ == "__main__":
    run()
