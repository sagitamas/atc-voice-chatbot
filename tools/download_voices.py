"""
Downloads the Piper voice models used in config.TTS_VOICES into config.PIPER_MODEL_DIR.
Only missing models are downloaded; the models found there but used by no voice are listed.

    python tools\\download_voices.py --> download what is missing
    python tools\\download_voices.py --check --> only show what is there and what is missing
    python tools\\download_voices.py --force --> download every used model again
"""
import argparse
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import config  # noqa: E402

def used_models() -> list[str]:
    """The distinct model names referenced by config.TTS_VOICES, in order."""
    return list(dict.fromkeys(spec["model"] for spec in config.TTS_VOICES.values()))

def is_present(model_dir: Path, model: str) -> bool:
    """Both files of a model are there."""
    return (model_dir / f"{model}.onnx").exists() and (model_dir / f"{model}.onnx.json").exists()

def main():
    parser = argparse.ArgumentParser(description="Download the Piper voices used in config.TTS_VOICES")
    parser.add_argument("--check", action="store_true", help="only show the status, download nothing")
    parser.add_argument("--force", action="store_true", help="download every used model again")
    args = parser.parse_args()

    model_dir = Path(config.PIPER_MODEL_DIR)
    model_dir.mkdir(parents=True, exist_ok=True)
    models = used_models()
    missing = [m for m in models if args.force or not is_present(model_dir, m)]

    print(f"Model folder: {model_dir}")
    print(f"{len(models)} model(s) used by {len(config.TTS_VOICES)} voice(s):")
    for m in models:
        print(f"  {'missing ' if not is_present(model_dir, m) else 'present '} {m}")

    unused = sorted(p.name[:-len('.onnx')] for p in model_dir.glob("*.onnx") if p.name[:-len('.onnx')] not in models)
    if unused:
        print("Present but used by no voice (can be deleted):")
        for m in unused:
            print(f"  {m}")

    if args.check:
        return
    if not missing:
        print("Nothing to download.")
        return

    from piper.download_voices import download_voice
    failed = []
    for i, m in enumerate(missing, 1):
        print(f"[{i}/{len(missing)}] Downloading {m} …", flush=True)
        try:
            download_voice(m, model_dir, force_redownload=args.force)
        except Exception as e:
            print(f"  failed: {e}")
            failed.append(m)

    print()
    if failed:
        print(f"{len(failed)} model(s) could not be downloaded: {', '.join(failed)}")
        print("Check the names against: python -m piper.download_voices")
        sys.exit(1)
    print(f"Done: {len(missing)} model(s) downloaded.")

if __name__ == "__main__":
    main()