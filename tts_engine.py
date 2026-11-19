"""
Text-to-Speech engine using Piper TTS. Reads the radio response aloud and optionally saves it to a WAV file.
"""
import threading
import json
from pathlib import Path
import numpy as np
import config

PLAYBACK_HOST_API = "MME"   # Windows host API used for playback: resamples to any device, works from any thread


def output_devices() -> list[tuple[int, str]]:
    """Audio output devices as (sounddevice index, name), one entry per device (MME host API)."""
    import sounddevice as sd
    apis = {i: a["name"] for i, a in enumerate(sd.query_hostapis())}
    return [(i, d["name"]) for i, d in enumerate(sd.query_devices())
            if d["max_output_channels"] > 0 and apis.get(d["hostapi"]) == PLAYBACK_HOST_API
            and "Sound Mapper" not in d["name"]]


def default_output_device() -> tuple[int | None, str]:
    """The system default output device (index, name)."""
    import sounddevice as sd
    idx = sd.default.device[1]
    if idx is None or idx < 0:
        return None, "unknown"
    return idx, sd.query_devices(idx)["name"]


def find_output_device(name_part: str | None) -> int | None:
    """Index of the first output device whose name contains name_part (None = system default)."""
    if not name_part:
        return None
    for idx, name in output_devices():
        if name_part.lower() in name.lower():
            return idx
    print(f"[TTS] No output device matching {name_part!r} - using the system default.")
    return None


class TTSEngine:
    """Piper TTS wrapper: reads text aloud and/or saves it to a file."""

    def __init__(self, enabled: bool = True, output_device: int | None = None):
        self.enabled = enabled
        self.output_device = output_device # sounddevice index; None = system default
        self.last_error: str | None = None # why the last speak() did not play
        self._models = {}
        self._lock = threading.Lock()
        
    def _model(self, name:str):
        """(PiperVoice, sample rate) of a model, loaded on first use; None if it cannot be loaded."""
        with self._lock:
            if name not in self._models:
                self._models[name] = self._load(name)
            return self._models[name]

    @staticmethod
    def _load(name: str):
        from piper import PiperVoice
        path = Path(config.PIPER_MODEL_DIR) / f"{name}.onnx"
        json_path = Path(f"{path}.json")
        if not path.exists() or not json_path.exists():
            print(f"[TTS] Model not found: {path} - run: python tools\\download_voices.py")
            return None
        sample_rate = json.loads(json_path.read_text(encoding="utf-8"))["audio"]["sample_rate"]
        print(f"[TTS] Loading {name}…")
        return PiperVoice.load(str(path), str(json_path)), sample_rate

    def preload(self):
        """Loads every model used in config.TTS_VOICES in advance (faster first readbacks)."""
        if self.enabled:
            for spec in config.TTS_VOICES.values():
                self._model(spec["model"])

    def speak(self, text: str, voice: str = "default") -> bool:
        """
        Reads the text aloud in the given voice (a key of config.TTS_VOICES); blocks until played.
        Returns True if it was played; otherwise False and the reason is in self.last_error.
        """
        self.last_error = None
        if not self.enabled:
            return False
        spec = config.TTS_VOICES.get(voice, config.TTS_VOICES["default"])
        model = self._model(spec["model"])
        if model is None: # model missing -> the default voice
            spec = config.TTS_VOICES["default"]
            model = self._model(spec["model"])
        if model is None:
            self.last_error = "no Piper voice could be loaded"
            return False

        piper_voice, sample_rate = model
        try:
            import sounddevice as sd
            from piper import SynthesisConfig
            syn = SynthesisConfig(speaker_id=spec.get("speaker"), length_scale=spec.get("length_scale"),
                                  volume=spec.get("volume", 1.0))
            audio = b"".join(chunk.audio_int16_bytes for chunk in piper_voice.synthesize(text, syn_config=syn))
            sd.play(np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0,
                    samplerate=sample_rate, device=self.output_device)
            sd.wait()
            return True
        except Exception as e:
            self.last_error = f"playback error: {e}"
            print(f"[TTS] {self.last_error}")
            return False