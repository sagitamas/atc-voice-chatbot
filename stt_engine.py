"""
Speech-to-Text: transcribes the voice into text.

Structure (modular, the model is easy to swap):
  - Recorder: microphone recording (sounddevice), start() / stop() -> WAV bytes
  - STTBackend: common interface: transcribe(wav_bytes, prompt) -> Transcript
  - GroqWhisperSTT: Whisper in the cloud via the Groq API (whisper-large-v3-turbo / whisper-large-v3)
  - create_stt(...): creates a backend by name (the "backend" of a config.STT_MODELS entry)

Adding a new model: write an STTBackend subclass and register it in BACKENDS.
"""

import io
import re
import time
import numpy as np
from dataclasses import dataclass, asdict
from phraseology import TELEPHONY

# Basic ATC vocabulary for the Whisper prompt (helps it spell technical terms correctly)
ATC_VOCAB = ("ATC radio instruction. Climb, descend and maintain flight level, "
             "turn left heading, turn right heading, reduce speed, increase speed, knots, niner.")


@dataclass
class Transcript:
    text: str = "" # the heard text
    backend: str = "" # the backend that produced it e.g. "groq"
    model: str = "" # exact model name
    latency_ms: int = 0 # the time it took to transcribe, in milliseconds 
    duration_s: float = 0.0 # the duration of the audio, in seconds
    radio: dict | None = None # RadioChannel parameters applied before transcription, 
    error: str | None = None # why there is no text: empty or too quiet, API error

    def to_dict(self) -> dict:
        return asdict(self)


def speech_problem(wav_bytes: bytes, min_level: float = 0.005, min_duration_s: float = 0.3) -> str | None:
    """
    Returns why a recording should NOT be transcribed, or None if it looks like speech.
    """
    from radio_channel import read_wav
    if not wav_bytes:
        return "Empty recording"
    audio, sr = read_wav(wav_bytes)
    if len(audio) < sr * min_duration_s:
        return f"Recording too short ({len(audio) / sr:.1f} s)"
    n = max(1, sr // 50)
    frames = audio[: len(audio) // n * n].reshape(-1, n)
    loudest = float(np.sqrt((frames ** 2).mean(axis=1)).max())
    if loudest < min_level:
        return f"No speech detected (level {loudest:.4f} < {min_level}) - is the microphone muted?"
    return None


def written_callsign(callsign: str) -> str:
    """As model writes it: 'WZZ9655' -> 'Wizz Air 9655', 'RYR69TW' -> 'Ryanair 69TW'."""
    cs = callsign.upper().strip()
    m = re.match(r"^([A-Z]{2,3})(\d+[A-Z]*)$", cs)
    if not m:
        return cs
    name = TELEPHONY.get(m[1])
    return f"{name.title() if name else m[1]} {m[2]}"

def build_prompt(callsigns: list[str] | None = None) -> str:
    """
    Whisper prompt: ATC vocabulary + the radio names of ALL airlines in the simulation.
    """
    if not callsigns:
        return ATC_VOCAB
    names = sorted({written_callsign(c).rsplit(" ", 1)[0] for c in callsigns})
    return f"{ATC_VOCAB} Callsigns: {', '.join(names)}."


# Microphone
class Recorder:
    """Microphone recording: start() begins, stop() ends it and returns WAV bytes."""

    def __init__(self, sample_rate: int = 16000, device=None):
        self.sample_rate = sample_rate
        self.device = device
        self._stream = None
        self._chunks = []

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def start(self):
        import sounddevice as sd
        self._chunks = []
        self._stream = sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="int16",
                                      device=self.device, callback=self._callback)
        self._stream.start()

    def _callback(self, indata, frames, t, status):
        self._chunks.append(indata.copy())

    def stop(self) -> tuple[bytes, float]:
        """Returns: (WAV bytes, duration in seconds)."""
        if self._stream is None:
            return b"", 0.0
        self._stream.stop()
        self._stream.close()
        self._stream = None
        if not self._chunks:
            return b"", 0.0
        audio = np.concatenate(self._chunks)
        return to_wav(audio, self.sample_rate), len(audio) / self.sample_rate


def to_wav(audio: np.ndarray, sample_rate: int) -> bytes:
    import soundfile as sf
    buf = io.BytesIO()
    sf.write(buf, audio, sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


# Backends 
class STTBackend:
    """Common interface for every STT model."""
    name = "base"

    def __init__(self, model: str, language: str = "en"):
        self.model = model
        self.language = language

    def _transcribe(self, wav_bytes: bytes, prompt: str) -> str:
        raise NotImplementedError

    def transcribe(self, wav_bytes: bytes, prompt: str = ATC_VOCAB) -> Transcript:
        t = Transcript(backend=self.name, model=self.model)
        if not wav_bytes:
            t.error = "Empty recording"
            return t
        t0 = time.perf_counter()
        try:
            t.text = self._transcribe(wav_bytes, prompt).strip()
            if not re.search(r"[A-Za-z0-9]", t.text):   # only punctuation, e.g. "." on noise
                t.text = ""
        except Exception as e:
            t.error = f"STT error: {e}"
        t.latency_ms = int((time.perf_counter() - t0) * 1000)
        return t

class GroqWhisperSTT(STTBackend):
    """Whisper via the Groq API (same key as the LLM)."""
    name = "groq"

    def __init__(self, model: str = "whisper-large-v3-turbo", language: str = "en",
                 api_key: str = "", client=None):
        super().__init__(model, language)
        if client is None:
            from groq import Groq
            client = Groq(api_key=api_key)
        self.client = client

    def _transcribe(self, wav_bytes: bytes, prompt: str) -> str:
        resp = self.client.audio.transcriptions.create(
            file=("audio.wav", wav_bytes),
            model=self.model,
            language=self.language,
            prompt=prompt,
            temperature=0.0,
            response_format="json",
        )
        return resp.text

BACKENDS = {
    "groq": GroqWhisperSTT,
}


def create_stt(backend: str, model: str, language: str = "en", **kwargs) -> STTBackend:
    if backend not in BACKENDS:
        raise ValueError(f"Unknown STT backend: {backend}. Available: {list(BACKENDS)}")
    return BACKENDS[backend](model=model, language=language, **kwargs)
