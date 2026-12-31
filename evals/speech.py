"""Compare TinyASR with Whisper on your own recordings.

    uv run python -m evals.speech recordings/
    uv run --with faster-whisper python -m evals.speech recordings/ --whisper base.en

The folder holds pairs: `1.wav` and `1.txt` with the words that were said. Each recording is
first reduced to 8 kHz, the quality of a phone call.

TinyASR writes numbers as digits ("7:30", "0771234567"), so write them that way in the .txt files
too. Otherwise a number that was heard correctly counts as wrong.
"""

from __future__ import annotations

import argparse
import re
import time
import wave
from pathlib import Path

import jiwer
import numpy as np
from livekit import rtc
from livekit.plugins import tinyasr
from livekit.plugins.tinyasr import models


def phone_quality(path: Path) -> tuple[np.ndarray, float]:
    """16 kHz sound that has passed through 8 kHz, and its length in seconds."""
    with wave.open(str(path)) as file:
        if file.getsampwidth() != 2:
            raise SystemExit(f"{path.name}: save it as 16-bit WAV")
        rate, channels = file.getframerate(), file.getnchannels()
        frame = rtc.AudioFrame(
            file.readframes(file.getnframes()), rate, channels, file.getnframes()
        )
    if channels != 1:
        raise SystemExit(f"{path.name}: save it with one channel (mono)")
    for target in (8_000, 16_000):
        if frame.sample_rate != target:
            resampler = rtc.AudioResampler(frame.sample_rate, target)
            frame = rtc.combine_audio_frames([*resampler.push(frame), *resampler.flush()])
    samples = np.frombuffer(frame.data, dtype=np.int16).astype(np.float32) / 32768
    return samples, frame.duration


def plain(text: str) -> str:
    """Punctuation and capitals are not mistakes."""
    return " ".join(re.sub(r"[^\w\s']", " ", text.lower()).split())


def tinyasr_reader():
    model = tinyasr.load("en")
    code = models.language_in(model, "en")

    def read(sound: np.ndarray) -> str:
        words = model.transcribe(sound, language=code, beam=4, keyterms=[])
        return " ".join(word["text"].strip() for word in words)

    return read


def whisper_reader(size: str):
    from faster_whisper import WhisperModel

    model = WhisperModel(size, device="cpu", compute_type="int8")

    def read(sound: np.ndarray) -> str:
        segments, _ = model.transcribe(sound, language="en")
        return " ".join(segment.text for segment in segments)

    return read


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--whisper", metavar="SIZE", help="also run faster-whisper, e.g. base.en")
    arguments = parser.parse_args()
    pairs = [(path, path.with_suffix(".txt")) for path in sorted(arguments.folder.glob("*.wav"))]
    pairs = [(sound, text) for sound, text in pairs if text.exists()]
    if not pairs:
        raise SystemExit("No recordings found. Each .wav needs a .txt with the same name.")
    sounds = [phone_quality(sound) for sound, _ in pairs]
    truth = [plain(text.read_text(encoding="utf-8")) for _, text in pairs]
    total = sum(length for _, length in sounds)

    readers = {"TinyASR": tinyasr_reader()}
    if arguments.whisper:
        readers[f"Whisper {arguments.whisper}"] = whisper_reader(arguments.whisper)
    print(f"{len(pairs)} recordings, {total:.0f} seconds, at phone quality\n")
    print(f"{'':20}{'wrong words':>12}{'time per second of sound':>28}")
    for name, read in readers.items():
        read(sounds[0][0])  # The first run is slower and says nothing about a call.
        started = time.perf_counter()
        heard = [plain(read(sound)) for sound, _ in sounds]
        took = time.perf_counter() - started
        print(f"{name:20}{jiwer.wer(truth, heard):>12.1%}{took / total:>27.2f}s")
        for (path, _), said, words in zip(pairs, truth, heard, strict=True):
            if said != words:
                print(f"    {path.name}: {said!r} became {words!r}")


if __name__ == "__main__":
    main()
