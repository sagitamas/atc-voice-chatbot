"""
Listen to Piper voices, to choose the speakers for config.TTS_VOICES.

    python tools\\audition_voices.py --pilots --> the pilot voices in config.py
    python tools\\audition_voices.py --all -->every voice in config.py
    python tools\\audition_voices.py en_GB-vctk-medium --> every speaker of a model
    python tools\\audition_voices.py en_GB-vctk-medium 3 17 88 --> only these speakers of a model
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np # noqa: E402
import sounddevice as sd # noqa: E402
from piper import PiperVoice, SynthesisConfig # noqa: E402

import config # noqa: E402

PHRASE = "Climbing flight level three five zero, Wizz Air one seven zero zero."
_models = {}


def load(model: str):
    """(PiperVoice, sample rate, speaker names by id, number of speakers) of a model, loaded once."""
    if model not in _models:
        path = Path(config.PIPER_MODEL_DIR) / f"{model}.onnx"
        cfg = json.loads(Path(str(path) + ".json").read_text(encoding="utf-8"))
        n = cfg.get("num_speakers", 1)
        names = {i: code for code, i in cfg.get("speaker_id_map", {}).items()}
        print(f"Loading {model} ({n} speaker(s))…", flush=True)
        _models[model] = (PiperVoice.load(str(path), str(path) + ".json"),
                          cfg.get("audio", {}).get("sample_rate", 22050), names, n)
    return _models[model]


def play(label: str, model: str, speaker=None, length_scale=None) -> str:
    """Speaks PHRASE with one voice; returns the key the user pressed."""
    voice, rate, names, n = load(model)
    speaker = speaker if n > 1 else None
    syn = SynthesisConfig(speaker_id=speaker, length_scale=length_scale)
    audio = b"".join(chunk.audio_int16_bytes for chunk in voice.synthesize(PHRASE, syn_config=syn))
    who = f"  (speaker {speaker} = {names.get(speaker, '?')})" if speaker is not None else ""
    print(f"▶ {label}{who}", flush=True)
    sd.play(np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0, samplerate=rate)
    sd.wait()
    return input("  Enter = next, r = repeat, q = quit: ").strip().lower()


def run(items: list):
    """items: (label, model, speaker, length_scale) played one after the other."""
    i = 0
    while i < len(items):
        key = play(*items[i])
        if key == "q":
            return
        if key != "r":
            i += 1


def main():
    parser = argparse.ArgumentParser(description="Listen to Piper voices")
    parser.add_argument("model", nargs="?", help="a model in piper_models, e.g. en_GB-vctk-medium")
    parser.add_argument("speakers", nargs="*", type=int, help="speaker ids (default: all of the model)")
    parser.add_argument("--pilots", action="store_true", help="the pilot voices in config.TTS_PILOT_VOICES")
    parser.add_argument("--all", action="store_true", help="every voice in config.TTS_VOICES")
    args = parser.parse_args()

    if args.pilots or args.all:
        names = config.TTS_PILOT_VOICES if args.pilots else list(config.TTS_VOICES)
        items = [(name, config.TTS_VOICES[name]["model"], config.TTS_VOICES[name].get("speaker"),
                  config.TTS_VOICES[name].get("length_scale")) for name in names]
    elif args.model:
        n = load(args.model)[3]
        items = [(args.model, args.model, s, None) for s in (args.speakers or range(n))]
    else:
        parser.print_help()
        return
    run(items)


if __name__ == "__main__":
    main()