"""Generate a small, rights-free test track for local smoke tests."""

from __future__ import annotations

import argparse
import math
import struct
import wave
from pathlib import Path


def build_demo(path: Path, *, bpm: float = 128.0, seconds: float = 24.0) -> None:
    sample_rate = 44_100
    beat_seconds = 60.0 / bpm
    total_frames = int(sample_rate * seconds)
    path.parent.mkdir(parents=True, exist_ok=True)

    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)

        chunk: list[bytes] = []
        for frame in range(total_frames):
            time_s = frame / sample_rate
            beat_phase = (time_s % beat_seconds) / beat_seconds
            beat_index = int(time_s / beat_seconds)

            click = 0.0
            if beat_phase < 0.035:
                decay = math.exp(-beat_phase * 130)
                click_frequency = 1800.0 if beat_index % 4 == 0 else 1050.0
                click = math.sin(2 * math.pi * click_frequency * time_s) * decay

            bass_frequency = 55.0 * (2 ** ((beat_index // 4) % 4 / 12))
            bass = math.sin(2 * math.pi * bass_frequency * time_s) * 0.15
            phrase = 0.75 + 0.25 * math.sin(2 * math.pi * time_s / 8.0)
            value = max(-1.0, min(1.0, (click * 0.75 + bass) * phrase))
            chunk.append(struct.pack("<h", int(value * 32767)))

            if len(chunk) >= 8192:
                output.writeframes(b"".join(chunk))
                chunk.clear()

        if chunk:
            output.writeframes(b"".join(chunk))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", nargs="?", default=".tmp/pulseforge-demo.wav")
    parser.add_argument("--bpm", type=float, default=128.0)
    parser.add_argument("--seconds", type=float, default=24.0)
    arguments = parser.parse_args()
    build_demo(Path(arguments.output), bpm=arguments.bpm, seconds=arguments.seconds)
    print(Path(arguments.output).resolve())
