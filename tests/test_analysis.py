from __future__ import annotations

import hashlib
import math
import wave
from pathlib import Path

import numpy as np
import pytest

from app import config, storage
from app.analysis import (
    HOP_LENGTH,
    AudioAnalysisError,
    _infer_meter_candidates,
    _infer_offset_candidates,
    analyze_audio,
    apply_timing_update,
)
from app.models import TimingPoint, TimingUpdate


def _write_click_track(
    path: Path,
    *,
    bpm: float = 120.0,
    seconds: float = 8.0,
    sample_rate: int = 22_050,
) -> None:
    samples = np.zeros(round(seconds * sample_rate), dtype=np.float32)
    interval = 60.0 / bpm
    click_length = round(0.045 * sample_rate)
    click_time = np.arange(click_length) / sample_rate
    envelope = np.exp(-click_time * 55)
    for beat_index, beat_time in enumerate(np.arange(0.25, seconds, interval)):
        start = round(beat_time * sample_rate)
        frequency = 1_300 if beat_index % 4 == 0 else 850
        click = np.sin(2 * math.pi * frequency * click_time) * envelope
        end = min(samples.size, start + click.size)
        samples[start:end] += click[: end - start]
    samples += 0.025 * np.sin(
        2 * math.pi * 220 * np.arange(samples.size) / sample_rate
    )
    pcm = np.clip(samples, -1, 1)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes((pcm * 32_767).astype("<i2").tobytes())


def test_fast_analysis_extracts_reusable_music_features(tmp_path: Path) -> None:
    audio_path = tmp_path / "click.wav"
    _write_click_track(audio_path)
    fingerprint = hashlib.sha256(audio_path.read_bytes()).hexdigest()
    progress: list[tuple[int, str]] = []

    result = analyze_audio(audio_path, fingerprint, lambda value, text: progress.append((value, text)))

    assert result.audio_sha256 == fingerprint
    assert result.analyzer_version == config.ANALYZER_VERSION
    assert result.duration_ms == pytest.approx(8_000, abs=50)
    assert min(abs(result.bpm - candidate) for candidate in (120, 60, 240)) < 4
    assert len(result.bpm_candidates) == 3
    assert result.meter_candidates
    assert result.offset_candidates
    assert result.meter_confidence == result.meter_candidates[0].confidence
    assert result.offset_confidence == result.offset_candidates[0].confidence
    assert result.meter_denominator in {4, 8}
    assert len(result.beats) >= 10
    assert result.timing_points
    assert result.sections
    assert result.sections[0].start_ms == 0
    assert result.sections[-1].end_ms == result.duration_ms
    assert result.candidates
    assert {note.source for note in result.candidates} & {"beat", "percussive"}
    assert 100 <= len(result.waveform_peaks) <= 1_200
    assert all(0 <= peak <= 1 for peak in result.waveform_peaks)
    assert progress[-1] == (100, "分析完成")


def test_manual_timing_resnaps_candidates_and_confirms(tmp_path: Path) -> None:
    audio_path = tmp_path / "click.wav"
    _write_click_track(audio_path, seconds=5.0)
    result = analyze_audio(audio_path, "a" * 64)

    updated = apply_timing_update(
        result,
        TimingUpdate(
            bpm=150,
            offset_ms=100,
            meter=6,
            meter_denominator=8,
            timing_points=[
                TimingPoint(
                    offset_ms=2_500,
                    bpm=160,
                    meter=6,
                    meter_denominator=8,
                    source="manual",
                )
            ],
            confirmed=True,
        ),
    )

    assert updated.bpm == 150
    assert updated.offset_ms == 100
    assert updated.meter == 6
    assert updated.meter_denominator == 8
    assert updated.needs_confirmation is False
    assert updated.confidence == 1
    assert [point.offset_ms for point in updated.timing_points] == [100, 2_500]
    assert all(point.source == "manual" for point in updated.timing_points)
    assert updated.beats
    assert all(0 <= note.snapped_time_ms <= updated.duration_ms for note in updated.candidates)
    assert all(note.bar == int(note.beat // 6) for note in updated.candidates)


@pytest.mark.parametrize(
    ("expected_signature", "accents"),
    [
        ((4, 4), [1.0, 0.2, 0.55, 0.2]),
        ((3, 4), [1.0, 0.2, 0.2]),
        ((6, 8), [1.0, 0.15, 0.15, 0.6, 0.15, 0.15]),
    ],
)
def test_meter_candidates_follow_repeating_accents(
    expected_signature: tuple[int, int],
    accents: list[float],
) -> None:
    sample_rate = 22_050
    beat_times = np.arange(0.25, 24, 0.5)
    beat_frames = np.rint(beat_times * sample_rate / HOP_LENGTH).astype(int)
    envelope = np.zeros(int(beat_frames[-1]) + 20, dtype=float)
    for index, frame in enumerate(beat_frames):
        envelope[frame] = accents[index % len(accents)]

    candidates = _infer_meter_candidates(beat_times, beat_frames, envelope)

    assert (candidates[0].numerator, candidates[0].denominator) == expected_signature
    assert sum(candidate.confidence for candidate in candidates) == pytest.approx(
        1,
        abs=1e-5,
    )
    assert candidates[0].suggested_offset_ms == pytest.approx(250, abs=25)


def test_offset_candidates_remove_tracker_phase_error() -> None:
    sample_rate = 22_050
    true_times = np.arange(0.25, 12, 0.5)
    tracked_times = true_times + 0.024
    tracked_frames = np.rint(tracked_times * sample_rate / HOP_LENGTH).astype(int)
    true_frames = np.rint(true_times * sample_rate / HOP_LENGTH).astype(int)
    envelope = np.zeros(int(tracked_frames[-1]) + 20, dtype=float)
    envelope[true_frames] = 1
    meter = _infer_meter_candidates(
        tracked_times,
        tracked_frames,
        envelope,
    )[0]

    candidates = _infer_offset_candidates(
        tracked_times,
        envelope,
        sample_rate,
        meter,
        0.9,
    )

    assert len(candidates) == 3
    assert candidates[0].offset_ms == pytest.approx(250, abs=12)
    assert candidates[0].delta_ms < 0
    assert candidates[0].confidence > candidates[1].confidence
    assert candidates[0].estimated_error_ms <= 24


def test_corrupt_or_silent_audio_is_rejected_cleanly(tmp_path: Path) -> None:
    corrupt = tmp_path / "bad.wav"
    corrupt.write_bytes(b"this is not an audio file")

    with pytest.raises(AudioAnalysisError, match="decode failed"):
        analyze_audio(corrupt, "bad")

    silent = tmp_path / "silent.wav"
    with wave.open(str(silent), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(22_050)
        output.writeframes(b"\0\0" * 22_050)

    with pytest.raises(AudioAnalysisError, match="silence"):
        analyze_audio(silent, "silent")


def test_stage_checkpoints_resume_after_interruption_and_fail_closed(
    tmp_path: Path,
) -> None:
    audio_path = tmp_path / "checkpoint-click.wav"
    _write_click_track(audio_path, seconds=6.0)
    fingerprint = hashlib.sha256(audio_path.read_bytes()).hexdigest()
    checkpoint_directory = tmp_path / "analysis-checkpoints"

    class SimulatedInterruption(RuntimeError):
        pass

    def interrupt_after_onset(value: int, message: str) -> None:
        if value >= 44 and message == "Onset 提取完成":
            raise SimulatedInterruption

    with pytest.raises(SimulatedInterruption):
        analyze_audio(
            audio_path,
            fingerprint,
            interrupt_after_onset,
            checkpoint_directory=checkpoint_directory,
        )

    decode_path = checkpoint_directory / "decode.npz"
    hpss_path = checkpoint_directory / "hpss.npz"
    onset_path = checkpoint_directory / "onset.npz"
    beat_path = checkpoint_directory / "beat.npz"
    assert decode_path.is_file()
    assert hpss_path.is_file()
    assert onset_path.is_file()
    assert not beat_path.exists()
    preserved_mtimes = {
        path.name: path.stat().st_mtime_ns
        for path in (decode_path, hpss_path, onset_path)
    }

    progress: list[tuple[int, str]] = []
    resumed = analyze_audio(
        audio_path,
        fingerprint,
        lambda value, message: progress.append((value, message)),
        checkpoint_directory=checkpoint_directory,
    )
    assert resumed.audio_sha256 == fingerprint
    assert beat_path.is_file()
    assert {
        "已复用音频解码检查点",
        "已复用 HPSS 检查点",
        "已复用 onset 检查点",
    }.issubset({message for _, message in progress})
    assert {
        path.name: path.stat().st_mtime_ns
        for path in (decode_path, hpss_path, onset_path)
    } == preserved_mtimes

    decoded = storage.load_npz(decode_path)
    separated = storage.load_npz(hpss_path)
    assert decoded["y"].dtype == np.float16
    assert separated["harmonic"].dtype == np.float16
    assert separated["percussive"].dtype == np.float16
    assert sum(path.stat().st_size for path in checkpoint_directory.glob("*.npz")) < (
        audio_path.stat().st_size * 4
    )

    stale_progress: list[str] = []
    changed_sha = "b" * 64
    changed = analyze_audio(
        audio_path,
        changed_sha,
        lambda _value, message: stale_progress.append(message),
        checkpoint_directory=checkpoint_directory,
    )
    assert changed.audio_sha256 == changed_sha
    assert any("指纹不匹配" in message for message in stale_progress)
    assert str(storage.load_npz(decode_path)["__audio_sha256"].item()) == changed_sha

    version_progress: list[str] = []
    next_version = f"{config.ANALYZER_VERSION}-checkpoint-test"
    versioned = analyze_audio(
        audio_path,
        changed_sha,
        lambda _value, message: version_progress.append(message),
        checkpoint_directory=checkpoint_directory,
        analyzer_version=next_version,
    )
    assert versioned.analyzer_version == next_version
    assert any("版本或音频指纹不匹配" in message for message in version_progress)
    assert (
        str(storage.load_npz(onset_path)["__analyzer_version"].item())
        == next_version
    )

    hpss_path.write_bytes(b"not an npz checkpoint")
    corrupt_progress: list[str] = []
    recovered = analyze_audio(
        audio_path,
        changed_sha,
        lambda _value, message: corrupt_progress.append(message),
        checkpoint_directory=checkpoint_directory,
        analyzer_version=next_version,
    )
    assert recovered.duration_ms == pytest.approx(6_000, abs=50)
    assert any("检查点损坏" in message for message in corrupt_progress)
    repaired_hpss = storage.load_npz(hpss_path)
    assert str(repaired_hpss["__stage"].item()) == "hpss"


def test_npz_preflight_rejects_oversized_expansion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checkpoint = tmp_path / "oversized.npz"
    np.savez_compressed(checkpoint, values=np.zeros(8_192, dtype=np.uint8))
    monkeypatch.setattr(config, "ANALYSIS_CHECKPOINT_MAX_ARRAY_BYTES", 128)

    with pytest.raises(storage.CorruptRecord, match="expands beyond"):
        storage.load_npz(checkpoint)


def test_atomic_json_write_retries_transient_windows_sharing_violation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = tmp_path / "record.json"
    original_replace = storage.os.replace
    attempts = 0

    def flaky_replace(source: str, target: str | Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError(5, "simulated sharing violation")
        original_replace(source, target)

    monkeypatch.setattr(storage.os, "replace", flaky_replace)

    storage.write_json(destination, {"status": "ok"})

    assert attempts == 3
    assert destination.read_text(encoding="utf-8").strip() == '{\n  "status": "ok"\n}'
