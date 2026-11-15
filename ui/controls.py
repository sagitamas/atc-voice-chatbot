"""
Controls used on more than one page. Every component id gets the page's prefix ("pt", "ptt",
"ctl", "pttc"), and register_voice_callbacks(prefix, ...) wires them:

  speech model dropdown - switches the STT model (shared by all pages)
  readback output - the audio device the voice is played on, + "Test sound"
"""

from dash import Input, Output, callback, dcc, html

from tts_engine import default_output_device, output_devices
from ui.state import get_session

DEFAULT_DEVICE = "default" # dropdown value for "the Windows default device"
TEST_PHRASE = "Radio check, readability five."


def model_dropdown(prefix: str):
    app = get_session().app
    return dcc.Dropdown(id=f"{prefix}-model", value=app.stt_key, clearable=False, searchable=False,
                        className="dd model",
                        options=[{"label": m["label"], "value": k} for k, m in app.stt_models.items()])


def audio_output_control(prefix: str):
    """'Readback output' device dropdown + 'Test sound' button (the device is shared by all pages)."""
    tts = get_session().app.tts
    _, default_name = default_output_device()
    options = [{"label": f"Windows default - {default_name}", "value": DEFAULT_DEVICE}]
    options += [{"label": name, "value": idx} for idx, name in output_devices()]
    value = DEFAULT_DEVICE if tts.output_device is None else tts.output_device
    return html.Div(className="row audio-row", children=[
        html.Span("Readback output:", className="label"),
        dcc.Dropdown(id=f"{prefix}-audio-out", options=options, value=value, clearable=False,
                     searchable=False, className="dd audio"),
        html.Button("🔊 Test sound", id=f"{prefix}-audio-test", className="btn secondary small"),
    ])


def register_voice_callbacks(prefix: str, status_id: str):
    """Speech model dropdown + readback output dropdown + Test sound (model_dropdown, audio_output_control)."""

    @callback(Output(status_id, "children", allow_duplicate=True),
              Input(f"{prefix}-audio-out", "value"), prevent_initial_call=True)
    def change_output(value):
        s = get_session()
        s.app.tts.output_device = None if value == DEFAULT_DEVICE else int(value)
        name = default_output_device()[1] if value == DEFAULT_DEVICE else \
            next((n for i, n in output_devices() if i == value), str(value))
        s.log(f"Readback output: {name}")
        return f"Readback output: {name} – press “Test sound” to check it."

    @callback(Output(status_id, "children", allow_duplicate=True),
              Input(f"{prefix}-audio-test", "n_clicks"), prevent_initial_call=True)
    def test_sound(_):
        s = get_session()
        if s.speaking:
            return "Something is being played - try again in a moment."
        s.speak_in_background(TEST_PHRASE)
        return f"Playing “{TEST_PHRASE}” - if you hear nothing, choose another readback output."

    @callback(Output(status_id, "children", allow_duplicate=True),
              Input(f"{prefix}-model", "value"), prevent_initial_call=True)
    def change_model(model_key):
        s = get_session()
        label = s.app.stt_models[model_key]["label"]
        s.app.select_stt(model_key)
        s.log(f"Speech model: {label}")
        return f"Speech model: {label}"
