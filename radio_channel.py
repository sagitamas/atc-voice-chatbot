"""
Makes a clean microphone recording sound like a VHF radio transmission, before it goes to
the speech recogniser. Every step is a separate, parameterised function, so the effect can
be tuned (or new steps added) without touching the rest of the pipeline
"""
import io
from dataclasses import dataclass, asdict
from math import gcd

import numpy as np
from scipy.signal import butter, resample_poly, sosfiltfilt

def read_wav(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    """WAV bytes -> (mono float32 array in [-1, 1], sample rate)."""
    import soundfile as sf
    audio, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=True)
    return audio.mean(axis=1), sr


def write_wav(audio: np.ndarray, sample_rate: int) -> bytes:
    """Float array in [-1, 1] -> 16-bit PCM WAV bytes."""
    import soundfile as sf
    buf = io.BytesIO()
    sf.write(buf, np.clip(audio, -1.0, 1.0), sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()

def resample(audio: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    """Polyphase resampling (includes the anti-aliasing low-pass filter)."""
    if sr_in == sr_out:
        return audio.astype(np.float32)
    g = gcd(sr_in, sr_out)
    return resample_poly(audio, sr_out // g, sr_in // g).astype(np.float32)


def bandpass(audio: np.ndarray, sample_rate: int, low_hz: float | None, high_hz: float | None,
             order: int = 4) -> np.ndarray:
    """
    Butterworth band-pass (zero-phase). low_hz=None -> low-pass only, high_hz=None -> high-pass only.
    high_hz is capped just below the Nyquist frequency.
    """
    nyq = sample_rate / 2
    if high_hz is not None:
        high_hz = min(high_hz, 0.99 * nyq)
    if low_hz and high_hz:
        sos = butter(order, [low_hz, high_hz], btype="bandpass", fs=sample_rate, output="sos")
    elif low_hz:
        sos = butter(order, low_hz, btype="highpass", fs=sample_rate, output="sos")
    elif high_hz:
        sos = butter(order, high_hz, btype="lowpass", fs=sample_rate, output="sos")
    else:
        return audio.astype(np.float32)
    return sosfiltfilt(sos, audio).astype(np.float32)


def band_limit(audio: np.ndarray, sample_rate: int, target_rate: int = 8000,
               low_hz: float | None = 300, high_hz: float | None = 3400,
               order: int = 4) -> tuple[np.ndarray, int]:
    """narrowband radio channel: resample to target_rate, then band-pass filter."""
    out = resample(audio, sample_rate, target_rate)
    out = bandpass(out, target_rate, low_hz, high_hz, order)
    return out, target_rate


def speech_rms(audio: np.ndarray, sample_rate: int, frame_ms: float = 20,
               threshold_db: float = -30) -> float:
    """
    RMS level of the speech only: frames quieter than threshold_db (relative to the loudest
    frame) are treated as silence and ignored. Without this, pauses would lower the level
    and the noise would end up quieter than the requested SNR.
    """
    n = max(1, int(sample_rate * frame_ms / 1000))
    frames = audio[: len(audio) // n * n].reshape(-1, n) if len(audio) >= n else audio[None, :]
    frame_rms = np.sqrt(np.mean(frames ** 2, axis=1))
    if frame_rms.max() <= 0:
        return 0.0
    active = frame_rms[frame_rms >= frame_rms.max() * 10 ** (threshold_db / 20)]
    return float(np.sqrt(np.mean(active ** 2)))


def add_white_noise(audio: np.ndarray, snr_db: float | None, sample_rate: int = 8000,
                    seed: int | None = None) -> np.ndarray:
    """
    add Gaussian white noise. snr_db = speech level / noise level in dB
    (higher = cleaner; ~30 dB faint hiss, ~10 dB noisy radio, 0 dB as loud as the voice).
    snr_db=None -> no noise. seed makes the noise reproducible (for evaluation).
    """
    if snr_db is None:
        return audio
    level = speech_rms(audio, sample_rate)
    if level == 0:
        return audio
    noise_rms = level / 10 ** (snr_db / 20)
    rng = np.random.default_rng(seed)
    noisy = audio + rng.normal(0.0, noise_rms, size=audio.shape).astype(np.float32)
    return np.clip(noisy, -1.0, 1.0).astype(np.float32)


# The whole channel 
@dataclass
class RadioChannel:
    """All radio-effect parameters in one place; apply() runs the steps in order."""
    enabled: bool = True
    sample_rate: int = 8000 # Hz, narrowband output rate
    low_hz: float | None = 300 # band-pass lower edge (None = no high-pass)
    high_hz: float | None = 3400 # band-pass upper edge (None = no low-pass)
    filter_order: int = 4
    snr_db: float | None = 20 # white noise level (None = no noise)
    seed: int | None = None # fixed seed = identical noise every time

    def apply(self, audio: np.ndarray, sample_rate: int) -> tuple[np.ndarray, int]:
        if not self.enabled:
            return audio, sample_rate
        out, sr = band_limit(audio, sample_rate, self.sample_rate,
                             self.low_hz, self.high_hz, self.filter_order)
        out = add_white_noise(out, self.snr_db, sr, self.seed)
        return out, sr

    def apply_wav(self, wav_bytes: bytes) -> bytes:
        """WAV bytes in -> processed WAV bytes out."""
        audio, sr = read_wav(wav_bytes)
        out, sr = self.apply(audio, sr)
        return write_wav(out, sr)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_config(cls) -> "RadioChannel":
        import config
        band = config.RADIO_BAND_HZ
        return cls(enabled=config.RADIO_ENABLED,
                   sample_rate=config.RADIO_SAMPLE_RATE,
                   low_hz=band[0], high_hz=band[1],
                   filter_order=config.RADIO_FILTER_ORDER,
                   snr_db=config.RADIO_SNR_DB,
                   seed=config.RADIO_SEED)