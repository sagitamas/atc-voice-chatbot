"""
Text-to-Speech engine using Piper TTS.
Reads the radio response aloud and optionally saves it to a WAV file.
"""

import json
from pathlib import Path
import numpy as np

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

    def __init__(self, model_dir: str, model_name: str = "en_US-lessac-medium",
                 enabled: bool = True, output_dir: str | None = None, output_device: int | None = None):
        self.model_dir = Path(model_dir)
        self.model_name = model_name
        self.enabled = enabled
        self.output_dir = Path(output_dir) if output_dir else None
        self.output_device = output_device   # sounddevice index; None = system default
        self.last_error: str | None = None   # why the last speak() did not play
        self._voice = None
        self._sample_rate = 22050  # default, overridden from the model config
        self._loaded = False

    def _load(self) -> bool:
        """Loads the Piper model. Runs only once."""
        if self._voice is not None:
            return True
        if self._loaded:
            return False  # an earlier attempt failed

        self._loaded = True

        try:
            from piper.voice import PiperVoice
        except ImportError:
            print("[TTS] Piper is not installed.")
            print("[TTS] Run: pip install piper-tts sounddevice numpy")
            return False

        model_path  = self.model_dir / f"{self.model_name}.onnx"
        config_path = self.model_dir / f"{self.model_name}.onnx.json"

        if not model_path.exists():
            print(f"[TTS] Model not found: {model_path}")
            return False

        # Read the sample rate from the model config
        if config_path.exists():
            with open(config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            self._sample_rate = cfg.get("audio", {}).get("sample_rate", 22050)

        print(f"[TTS] Loading Piper model: {self.model_name}...")
        self._voice = PiperVoice.load(str(model_path), str(config_path))
        print(f"[TTS] Ready! (sample_rate={self._sample_rate})")
        return True

    def _synthesize_raw(self, text: str) -> bytes:
        """Synthesises text into raw 16-bit mono audio bytes (Piper yields AudioChunk objects)."""
        return b"".join(chunk.audio_int16_bytes for chunk in self._voice.synthesize(text))

    def speak(self, text: str, save_path: str | Path | None = None) -> bool:
        """
        Reads the text aloud and/or saves it to a WAV file.

        Args:
            text: the text to read
            save_path: if given, the WAV is saved here (in addition to playback).
                       If output_dir is set and save_path is not,
                       it is saved there automatically.
        Returns:
            True if it was played; otherwise False and the reason is in self.last_error.
        """
        self.last_error = None
        if not self.enabled:
            return False

        if not self._load():
            self.last_error = "the Piper voice could not be loaded"
            print(f"[TTS] (no audio): {text}")
            return False

        try:
            import wave
            import sounddevice as sd

            print(f"[TTS] Speaking...")

            # Synthesise raw audio
            audio_bytes = self._synthesize_raw(text)

            if not audio_bytes:
                self.last_error = "empty audio -> synthesis failed"
                print("[TTS] Empty audio -> synthesis failed.")
                return False

            # Save to WAV if needed
            target = save_path or self._auto_save_path(text)
            if target:
                target = Path(target)
                target.parent.mkdir(parents=True, exist_ok=True)
                with wave.open(str(target), "wb") as wav_file:
                    wav_file.setnchannels(1)
                    wav_file.setsampwidth(2)
                    wav_file.setframerate(self._sample_rate)
                    wav_file.writeframes(audio_bytes)
                print(f"[TTS] WAV saved: {target}")

            # Playback
            audio = np.frombuffer(audio_bytes, dtype=np.int16)
            audio_f32 = audio.astype(np.float32) / 32768.0
            sd.play(audio_f32, samplerate=self._sample_rate, device=self.output_device)
            sd.wait()
            return True

        except ImportError:
            self.last_error = "sounddevice is missing (pip install sounddevice)"
            print("[TTS] sounddevice is missing. Run: pip install sounddevice")
        except Exception as e:
            self.last_error = f"playback error: {e}"
            print(f"[TTS] Playback error: {e}")
        return False

    def _auto_save_path(self, text: str) -> Path | None:
        """Generates a file name if output_dir is set."""
        if not self.output_dir:
            return None

        import re
        from datetime import datetime

        # File name: timestamp + the beginning of the text
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        slug = re.sub(r'[^a-zA-Z0-9]+', '_', text[:40]).strip('_').lower()
        return self.output_dir / f"{timestamp}_{slug}.wav"

    def preload(self):
        """Loads the model in advance (faster first speak)."""
        if self.enabled:
            self._load()
