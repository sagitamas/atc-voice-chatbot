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

# Pilot limits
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
HANDOVER_LEAD_S = int(os.environ.get("ATC_HANDOVER_LEAD_S", 90))
CONTROLLER_SERVES_NEIGHBOURS = True
RADAR_INTERVAL_S = 2.0

# Highlighting the searched / addressed aircraft on the radar
HIGHLIGHT_COLOR = (0, 170, 255)
DEFAULT_AC_COLOR = (0, 255, 0)

# TTS (Piper)
TTS_ENABLED = True
PIPER_MODEL_DIR = str(ROOT / "piper_models")
PIPER_MODEL_NAME = "en_US-lessac-medium"
TTS_OUTPUT_DIR = None
AUDIO_OUTPUT_DEVICE = None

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