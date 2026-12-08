"""
Store the configuration of the application.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API_KEY_PLACEHOLDER = "YOUR_GROQ_API_KEY"


def _load_key() -> str:
    """Groq key: the GROQ_API_KEY environment variable, or the first line of groq_key.txt."""
    key = os.environ.get("GROQ_API_KEY", "").strip()
    key_file = ROOT / "groq_key.txt"
    if not key and key_file.exists():
        key = key_file.read_text(encoding="utf-8").strip().splitlines()[0].strip()
    return key or API_KEY_PLACEHOLDER


# Groq LLM
GROQ_API_KEY = _load_key()
LLM_MODEL = "qwen/qwen3.8-27b"

# Default pilot limits: for aircraft types without data (see aircraft_limits.py)
MAX_LEVEL_FT = 45000
MIN_SPEED_KT = 150
MAX_SPEED_KT = 350

# BlueSky simulator
BLUESKY_DIR = ROOT / "bluesky"
BLUESKY_SCRIPT = "BlueSky.py"
ZMQ_HOST = "tcp://localhost:5555"
BS_HOST = "localhost"
BS_PORT = 10011

# Radio bus
BUS_HOST = os.environ.get("ATC_BUS_HOST", "localhost")
BUS_PUB_PORT = int(os.environ.get("ATC_BUS_PUB_PORT", 5570)) # stations publish here
BUS_SUB_PORT = int(os.environ.get("ATC_BUS_SUB_PORT", 5571)) # stations listen here
ENGINE_TIMEOUT_S = 30
PRACTICE_FREQUENCY = "123.450" # frequency used by Push-to-talk pages
CONTROLLER_LLM_MODEL = LLM_MODEL # the AI controller's model (can differ from the pilot's)
CONTROLLER_TRAFFIC_NM = 20 # traffic within this distance is shown to the AI controller
CONTROLLER_TRAFFIC_FT = 2000 # and within this many feet vertically

# AI <-> AI traffic
HANDOVER_LEAD_S = int(os.environ.get("ATC_HANDOVER_LEAD_S", 60))
CHECKIN_WINDOW_S = 20
CONTROLLER_SERVES_NEIGHBOURS = True
RADAR_INTERVAL_S = 2.0

# Highlighting the searched / addressed aircraft on the radar
HIGHLIGHT_COLOR = (0, 170, 255)
DEFAULT_AC_COLOR = (0, 255, 0)

# TTS (Piper)
TTS_ENABLED = True
PIPER_MODEL_DIR = str(ROOT / "piper_models")
PIPER_MODEL_NAME = "en_US-lessac-medium"
AUDIO_OUTPUT_DEVICE = None
TTS_VOICES = {
    "default": {"model": PIPER_MODEL_NAME}, # fallback
    "WEST":  {"model": "en_GB-alan-medium"}, # Budapest Control 133.205
    "EAST":  {"model": "en_GB-cori-medium"}, # Budapest Control 120.380
    "NORTH": {"model": "en_US-joe-medium"}, # Budapest Control 118.725
    "LOVV":  {"model": "en_GB-jenny_dioco-medium"}, # Wien Radar
    "LZBB":  {"model": "en_US-ryan-medium"}, # Bratislava Radar
    "UKLV":  {"model": "en_GB-northern_english_male-medium"},  # Lviv Radar
    "LRBB":  {"model": "en_US-amy-medium"}, # Bucharest Radar
    "LYBA":  {"model": "en_US-john-medium"}, # Beograd Center
    "LDZO":  {"model": "en_US-kristin-medium"}, # Zagreb Radar
    "LJLA":  {"model": "en_US-lessac-medium"}, # Ljubljana Radar
}

_PILOT_SPEAKERS = {
    # speaker ids of the multi-speaker models
    "en_GB-vctk-medium": [3, 17, 88, 81, 97, 79],
    "en_US-l2arctic-medium": [2, 12, 7, 21, 16, 5],
}

TTS_PILOT_VOICES = []
for _model, _ids in _PILOT_SPEAKERS.items():
    for _sid in _ids:
        _name = f"pilot_{_model.split('-')[1]}_{_sid}"
        TTS_VOICES[_name] = {"model": _model, "speaker": _sid}
        TTS_PILOT_VOICES.append(_name)

# Fixed voices for chosen aircraft (callsign -> a key of TTS_VOICES); the others get one from the pool
TTS_PILOT_VOICE_OVERRIDES = {
    "DLH12C": "pilot_vctk_3", # the demo aircraft
}


# Radio channel simulation (applied to the recording before STT)
RADIO_ENABLED = False
RADIO_SAMPLE_RATE = 8000
RADIO_BAND_HZ = (300, 3400)
RADIO_FILTER_ORDER = 4
RADIO_SNR_DB = 30
RADIO_SEED = None

# STT (speech recognition)
STT_ENABLED = True
STT_MODELS = {
    "groq-turbo":    {"label": "Groq Whisper large-v3-turbo (fast)",
                      "backend": "groq", "model": "whisper-large-v3-turbo"},
    "groq-large-v3": {"label": "Groq Whisper large-v3",
                      "backend": "groq", "model": "whisper-large-v3"},
}
STT_DEFAULT_MODEL = "groq-turbo"
STT_LANGUAGE = "en"
STT_MIN_LEVEL = 0.005
STT_MIN_DURATION_S = 0.3
STT_SAMPLE_RATE = 16000
STT_SAVE_DIR = None


# Demo aircraft: always added to the live scenario (on top of the live traffic), so the
# presentation has a known callsign and position. Empty list = live traffic only.
# Position: west of Budapest in the WEST sector, eastbound: EAST sector after ~6 min, Bucharest (LRBB) after ~22 min.
# spd_kts is ground speed (taken as TAS), converted to CAS like the live aircraft.
DEMO_AIRCRAFT = [
    {"callsign": "DLH12C", "type": "A320", "lat": 47.50, "lon": 17.80,
     "alt_ft": 34000, "hdg": 100, "spd_kts": 450},
]
