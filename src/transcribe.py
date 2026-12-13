#!/usr/bin/env python3
"""Local transcription for downloaded WhatsApp media.

Uses faster-whisper on CPU. Prints JSON: {ok, language, duration, text}.
Audio/video is processed locally; no media leaves this machine.
"""
import argparse
import json
import os
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("--model", default=os.environ.get("WHISPER_MODEL", "tiny"))
    parser.add_argument("--language", default=None)
    args = parser.parse_args()

    if not os.path.isfile(args.path):
        print(json.dumps({"ok": False, "error": "file_not_found"}))
        return 1

    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"faster_whisper_unavailable: {exc}"}))
        return 1

    model = WhisperModel(args.model, device="cpu", compute_type="int8")
    audio = args.path
    try:
        import numpy as np

        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", args.path, "-ar", "16000", "-ac", "1", "-f", "f32le", "-"],
            capture_output=True,
            timeout=300,
        )
        if proc.returncode == 0 and proc.stdout:
            audio = np.frombuffer(proc.stdout, dtype=np.float32)
        else:
            print(json.dumps({"ok": False, "error": "no_audio_stream"}))
            return 1
    except Exception:
        audio = args.path
    segments, info = model.transcribe(audio, language=args.language, vad_filter=True)
    text = " ".join(seg.text.strip() for seg in segments).strip()
    print(json.dumps({
        "ok": True,
        "language": info.language,
        "duration": info.duration,
        "text": text,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
