from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import numpy as np

from . import config, storage
from .models import (
    AnalysisResult,
    BeatPoint,
    CandidateNote,
    Section,
    TimingPoint,
    TimingUpdate,
)


ANALYSIS_SAMPLE_RATE = 22_050
HOP_LENGTH = 512
WAVEFORM_BUCKETS = 1_200
ProgressCallback = Callable[[int, str], None]
_CHECKPOINT_STAGES = frozenset({"decode", "hpss", "onset", "beat"})


class AudioAnalysisError(RuntimeError):
    pass


def _checkpoint_scalar(
    arrays: dict[str, np.ndarray],
    key: str,
) -> object:
    value = np.asarray(arrays[key])
    if value.size != 1:
        raise ValueError(f"Checkpoint field {key} is not scalar")
    return value.reshape(-1)[0].item()


class _AnalysisCheckpointCache:
    """One bounded cache slot per stage, keyed by audio and analyzer version."""

    def __init__(
        self,
        directory: Path,
        audio_sha256: str,
        analyzer_version: str,
        progress: ProgressCallback | None,
    ) -> None:
        self.directory = Path(directory)
        self.audio_sha256 = audio_sha256
        self.analyzer_version = analyzer_version
        self.progress = progress
        # A forced process termination can interrupt np.savez_compressed before
        # its finally block runs. Final checkpoint names are still atomic; clear
        # only their known hidden temp siblings before this new worker starts.
        for stage in _CHECKPOINT_STAGES:
            for temporary in self.directory.glob(f".{stage}.npz.*.tmp"):
                try:
                    temporary.unlink()
                except OSError:
                    pass

    def _path(self, stage: str) -> Path:
        if stage not in _CHECKPOINT_STAGES:
            raise ValueError(f"Unknown analysis checkpoint stage: {stage}")
        return self.directory / f"{stage}.npz"

    def _notice(self, value: int, message: str) -> None:
        _progress(self.progress, value, message)

    def load(self, stage: str, *, progress_value: int) -> dict[str, np.ndarray] | None:
        try:
            arrays = storage.load_npz(self._path(stage))
        except storage.RecordNotFound:
            return None
        except storage.StorageError:
            self._notice(progress_value, f"{stage} 检查点损坏，正在安全重建")
            return None

        try:
            metadata = {
                "format": int(_checkpoint_scalar(arrays, "__format_version")),
                "audio": str(_checkpoint_scalar(arrays, "__audio_sha256")),
                "analyzer": str(_checkpoint_scalar(arrays, "__analyzer_version")),
                "stage": str(_checkpoint_scalar(arrays, "__stage")),
            }
        except (KeyError, TypeError, ValueError, OverflowError):
            self._notice(progress_value, f"{stage} 检查点元数据无效，正在安全重建")
            return None
        if (
            metadata["format"] != config.ANALYSIS_CHECKPOINT_FORMAT_VERSION
            or metadata["audio"] != self.audio_sha256
            or metadata["analyzer"] != self.analyzer_version
            or metadata["stage"] != stage
        ):
            self._notice(progress_value, f"{stage} 检查点版本或音频指纹不匹配，已拒绝复用")
            return None
        return arrays

    def reject(self, stage: str, *, progress_value: int) -> None:
        self._notice(progress_value, f"{stage} 检查点内容无效，正在安全重建")

    def save(
        self,
        stage: str,
        arrays: dict[str, np.ndarray],
        *,
        progress_value: int,
    ) -> None:
        payload = {
            **arrays,
            "__format_version": np.asarray(
                config.ANALYSIS_CHECKPOINT_FORMAT_VERSION,
                dtype=np.int32,
            ),
            "__audio_sha256": np.asarray(self.audio_sha256),
            "__analyzer_version": np.asarray(self.analyzer_version),
            "__stage": np.asarray(stage),
        }
        try:
            storage.write_npz(self._path(stage), payload)
        except storage.StorageError:
            # A full/read-only disk must not turn otherwise valid analysis into
            # a failed job. The next run simply recomputes this stage.
            self._notice(progress_value, f"{stage} 检查点无法写入，本次继续分析")


def _compact_audio(values: np.ndarray) -> np.ndarray:
    """Use float16 on disk and in both cold/resumed paths for determinism."""

    return np.asarray(values, dtype=np.float16).astype(np.float32)


def _progress(callback: ProgressCallback | None, value: int, message: str) -> None:
    if callback:
        callback(value, message)


def _normalized(values: np.ndarray) -> np.ndarray:
    values = np.nan_to_num(np.asarray(values, dtype=float), nan=0.0, posinf=0.0, neginf=0.0)
    maximum = float(np.max(values)) if values.size else 0.0
    return values / maximum if maximum > 1e-12 else np.zeros_like(values)


def _waveform_peaks(y: np.ndarray, buckets: int = WAVEFORM_BUCKETS) -> list[float]:
    if y.size == 0:
        return []
    count = min(buckets, y.size)
    edges = np.linspace(0, y.size, count + 1, dtype=int)
    peaks = [
        float(np.max(np.abs(y[edges[index] : edges[index + 1]])))
        for index in range(count)
        if edges[index + 1] > edges[index]
    ]
    maximum = max(peaks, default=0.0)
    if maximum > 1e-12:
        peaks = [value / maximum for value in peaks]
    return [round(max(0.0, min(1.0, value)), 6) for value in peaks]


def _tempo_confidence(beat_times: np.ndarray, beat_strengths: np.ndarray, duration: float) -> float:
    if beat_times.size < 3:
        return 0.2
    intervals = np.diff(beat_times)
    intervals = intervals[(intervals > 0.08) & (intervals < 4.0)]
    if intervals.size < 2:
        return 0.25
    median = float(np.median(intervals))
    deviation = float(np.median(np.abs(intervals - median)) / max(median, 1e-6))
    regularity = math.exp(-7.5 * deviation)
    strength = float(np.mean(beat_strengths)) if beat_strengths.size else 0.4
    expected = max(1.0, duration / max(median, 1e-6))
    coverage = min(1.0, beat_times.size / expected)
    return max(0.05, min(0.99, 0.58 * regularity + 0.27 * strength + 0.15 * coverage))


def _estimate_tempo_and_beats(
    onset_envelope: np.ndarray,
    sample_rate: int,
) -> tuple[float, np.ndarray]:
    """Track a beat grid without librosa's Numba gufunc path.

    librosa.beat.beat_track can terminate the Python process (rather than raise)
    on a small subset of Windows/Numba combinations. Autocorrelation plus local
    peak tracking is deliberately conservative, deterministic, and sufficient
    for a timing workbench where uncertain grids are explicitly confirmed.
    """

    envelope = _normalized(onset_envelope)
    if envelope.size < 4 or float(np.max(envelope)) <= 1e-10:
        return 120.0, np.asarray([], dtype=int)

    centered = envelope - float(np.mean(envelope))
    frames_per_second = sample_rate / HOP_LENGTH
    minimum_lag = max(1, round(60 * frames_per_second / 240))
    maximum_lag = min(envelope.size - 2, round(60 * frames_per_second / 40))
    if maximum_lag <= minimum_lag:
        return 120.0, np.asarray([], dtype=int)

    scores: list[tuple[float, int, float]] = []
    for lag in range(minimum_lag, maximum_lag + 1):
        left = centered[:-lag]
        right = centered[lag:]
        denominator = math.sqrt(float(np.dot(left, left) * np.dot(right, right)))
        correlation = float(np.dot(left, right)) / denominator if denominator > 1e-12 else 0.0
        bpm = 60 * frames_per_second / lag
        # A weak, broad preference resolves common exact half-tempo ties while
        # allowing clearly supported slow/fast tempi to win.
        prior = math.exp(-0.5 * (math.log2(max(bpm, 1e-6) / 120) / 0.9) ** 2)
        scores.append((correlation + 0.08 * prior, lag, correlation))
    _, best_lag, best_correlation = max(
        scores,
        key=lambda item: (item[0], -abs(item[1] - frames_per_second / 2)),
    )
    initial_bpm = 60 * frames_per_second / best_lag
    # Resolve a strong and extremely common 0.5x ambiguity: if the octave-up
    # pulse is also well supported, use the musically useful 80-200 BPM range.
    if initial_bpm < 80 and best_lag >= minimum_lag * 2:
        octave_lag = max(minimum_lag, round(best_lag / 2))
        octave = min(scores, key=lambda item: abs(item[1] - octave_lag))
        if octave[2] >= max(0.08, best_correlation * 0.6):
            best_lag = octave[1]
    period = float(best_lag)
    tempo = max(20.0, min(400.0, 60 * frames_per_second / period))

    try:
        from scipy.signal import find_peaks

        peak_frames, properties = find_peaks(
            envelope,
            distance=max(1, round(period * 0.25)),
            prominence=0.035,
        )
        prominences = np.asarray(properties.get("prominences", np.zeros(peak_frames.size)))
    except Exception:
        peak_frames = (
            np.flatnonzero(
                (envelope[1:-1] >= envelope[:-2])
                & (envelope[1:-1] > envelope[2:])
                & (envelope[1:-1] >= 0.08)
            )
            + 1
        )
        prominences = envelope[peak_frames] if peak_frames.size else np.asarray([], dtype=float)
    if peak_frames.size == 0:
        return tempo, np.asarray([], dtype=int)

    ranked = sorted(
        range(peak_frames.size),
        key=lambda index: (
            -float(envelope[peak_frames[index]]),
            -float(prominences[index]) if index < prominences.size else 0,
            int(peak_frames[index]),
        ),
    )[:64]
    phases: list[float] = []
    for index in ranked:
        phase = float(peak_frames[index] % period)
        if all(abs(phase - existing) > max(1.0, period * 0.08) for existing in phases):
            phases.append(phase)
    if not phases:
        phases = [float(peak_frames[0] % period)]

    def phase_score(phase: float) -> float:
        expected = np.arange(phase, envelope.size, period)
        if expected.size == 0:
            return -1.0
        sampled: list[float] = []
        radius = max(1, round(period * 0.16))
        for position in expected:
            center = round(float(position))
            start = max(0, center - radius)
            end = min(envelope.size, center + radius + 1)
            sampled.append(float(np.max(envelope[start:end])) if end > start else 0.0)
        return float(np.mean(sampled))

    phase = max(phases, key=lambda candidate: (phase_score(candidate), -candidate))
    threshold = max(0.06, float(np.quantile(envelope[peak_frames], 0.25)) * 0.45)
    radius = max(1, round(period * 0.22))
    frames: list[int] = []
    started = False
    expected = phase
    active_period = period
    previous = -1
    while expected < envelope.size:
        center = round(expected)
        start = max(previous + 1, center - radius)
        end = min(envelope.size, center + radius + 1)
        if end <= start:
            expected += active_period
            continue
        local = start + int(np.argmax(envelope[start:end]))
        supported = float(envelope[local]) >= threshold
        if not started and not supported:
            expected += active_period
            continue
        started = True
        chosen = local if supported else max(previous + 1, center)
        if chosen >= envelope.size:
            break
        frames.append(chosen)
        if previous >= 0 and supported:
            observed = chosen - previous
            if active_period * 0.7 <= observed <= active_period * 1.3:
                active_period = 0.9 * active_period + 0.1 * observed
        previous = chosen
        expected = chosen + active_period
    return tempo, np.asarray(sorted(set(frames)), dtype=int)


def _find_onset_peaks(envelope: np.ndarray, *, minimum_distance: int = 1) -> np.ndarray:
    normalized = _normalized(envelope)
    if normalized.size < 3 or float(np.max(normalized)) <= 1e-10:
        return np.asarray([], dtype=int)
    height = max(0.045, float(np.quantile(normalized, 0.7)) * 0.45)
    try:
        from scipy.signal import find_peaks

        frames, _ = find_peaks(
            normalized,
            height=height,
            prominence=0.025,
            distance=max(1, minimum_distance),
        )
        return np.asarray(frames, dtype=int)
    except Exception:
        local = (
            np.flatnonzero(
                (normalized[1:-1] >= normalized[:-2])
                & (normalized[1:-1] > normalized[2:])
                & (normalized[1:-1] >= height)
            )
            + 1
        )
        if minimum_distance <= 1:
            return local.astype(int)
        kept: list[int] = []
        for frame in local:
            if not kept or int(frame) - kept[-1] >= minimum_distance:
                kept.append(int(frame))
            elif normalized[frame] > normalized[kept[-1]]:
                kept[-1] = int(frame)
        return np.asarray(kept, dtype=int)


def _timing_segments(
    beat_times: np.ndarray,
    fallback_bpm: float,
    confidence: float,
) -> list[TimingPoint]:
    first_ms = max(-60_000, round(float(beat_times[0]) * 1000)) if beat_times.size else 0
    if beat_times.size < 18:
        return [
            TimingPoint(
                offset_ms=first_ms,
                bpm=fallback_bpm,
                confidence=confidence,
            )
        ]

    intervals = np.diff(beat_times)
    valid = intervals[(intervals > 0.08) & (intervals < 4.0)]
    if valid.size < 12:
        return [
            TimingPoint(
                offset_ms=first_ms,
                bpm=fallback_bpm,
                confidence=confidence,
            )
        ]

    coefficient = float(np.std(valid) / max(np.mean(valid), 1e-6))
    if coefficient < 0.035:
        return [
            TimingPoint(
                offset_ms=first_ms,
                bpm=fallback_bpm,
                confidence=confidence,
            )
        ]

    window = 8
    local_bpms: list[tuple[int, float]] = []
    for start in range(0, intervals.size - window + 1, window):
        group = intervals[start : start + window]
        group = group[(group > 0.08) & (group < 4.0)]
        if group.size >= window // 2:
            local_bpms.append((start, 60.0 / float(np.median(group))))

    points = [
        TimingPoint(
            offset_ms=first_ms,
            bpm=fallback_bpm,
            confidence=confidence,
        )
    ]
    active_bpm = fallback_bpm
    for position, local_bpm in local_bpms[1:]:
        if not 20 <= local_bpm <= 400:
            continue
        relative_change = abs(local_bpm - active_bpm) / max(active_bpm, 1e-6)
        if relative_change >= 0.045 and len(points) < 12:
            anchor_index = min(position + 1, beat_times.size - 1)
            points.append(
                TimingPoint(
                    offset_ms=round(float(beat_times[anchor_index]) * 1000),
                    bpm=round(local_bpm, 6),
                    confidence=max(0.1, confidence * 0.75),
                )
            )
            active_bpm = local_bpm
    return points


@dataclass(slots=True)
class _MappedTiming:
    point: TimingPoint
    start_beat: float


class _BeatMap:
    def __init__(self, timing_points: Iterable[TimingPoint]):
        ordered = sorted(timing_points, key=lambda point: point.offset_ms)
        if not ordered:
            ordered = [TimingPoint(offset_ms=0, bpm=120)]
        self.entries: list[_MappedTiming] = [_MappedTiming(ordered[0], 0.0)]
        for point in ordered[1:]:
            previous = self.entries[-1]
            elapsed = point.offset_ms - previous.point.offset_ms
            beat = previous.start_beat + elapsed * previous.point.bpm / 60_000
            self.entries.append(_MappedTiming(point, beat))

    def _entry_for_time(self, time_ms: float) -> _MappedTiming:
        active = self.entries[0]
        for entry in self.entries[1:]:
            if entry.point.offset_ms > time_ms:
                break
            active = entry
        return active

    def _entry_for_beat(self, beat: float) -> _MappedTiming:
        active = self.entries[0]
        for entry in self.entries[1:]:
            if entry.start_beat > beat:
                break
            active = entry
        return active

    def time_to_beat(self, time_ms: float) -> float:
        active = self._entry_for_time(time_ms)
        return active.start_beat + (
            (time_ms - active.point.offset_ms) * active.point.bpm / 60_000
        )

    def beat_to_time(self, beat: float) -> float:
        active = self._entry_for_beat(beat)
        return active.point.offset_ms + (
            (beat - active.start_beat) * 60_000 / active.point.bpm
        )


def _beat_points(
    beat_times: np.ndarray,
    onset_envelope: np.ndarray,
    beat_frames: np.ndarray,
    meter: int,
) -> list[BeatPoint]:
    normalized = _normalized(onset_envelope)
    points: list[BeatPoint] = []
    for index, time_seconds in enumerate(beat_times):
        frame = int(beat_frames[index]) if index < beat_frames.size else -1
        strength = float(normalized[frame]) if 0 <= frame < normalized.size else 0.5
        points.append(
            BeatPoint(
                index=index,
                time_ms=max(0, round(float(time_seconds) * 1000)),
                strength=max(0.0, min(1.0, strength)),
                downbeat=index % meter == 0,
            )
        )
    return points


def _section_label(
    index: int,
    section_count: int,
    intensity: float,
    previous: float | None,
) -> str:
    if index == 0:
        return "intro"
    if index == section_count - 1:
        return "outro"
    if intensity >= 0.72:
        return "peak"
    if intensity <= 0.24:
        return "break"
    if previous is not None and intensity - previous >= 0.14:
        return "build"
    return "calm"


def _build_sections(
    librosa: object,
    y: np.ndarray,
    harmonic: np.ndarray,
    sample_rate: int,
    beat_frames: np.ndarray,
    beat_times: np.ndarray,
    duration_ms: int,
    meter: int,
) -> list[Section]:
    if duration_ms <= 0:
        return []
    if beat_times.size < meter * 2:
        return [
            Section(
                id="section_000",
                start_ms=0,
                end_ms=duration_ms,
                label="intro",
                intensity=0.5,
            )
        ]

    try:
        rms = librosa.feature.rms(y=y, hop_length=HOP_LENGTH)[0]
        chroma = librosa.feature.chroma_stft(
            y=harmonic,
            sr=sample_rate,
            hop_length=HOP_LENGTH,
            # Avoid librosa's automatic tuning estimator, which dispatches to
            # a Numba gufunc that is unstable on some Windows Python builds.
            tuning=0.0,
        )
        centroid = librosa.feature.spectral_centroid(
            y=y,
            sr=sample_rate,
            hop_length=HOP_LENGTH,
        )[0]
    except Exception:
        rms = np.ones(max(1, math.ceil(y.size / HOP_LENGTH)), dtype=float)
        chroma = np.zeros((12, rms.size), dtype=float)
        centroid = np.zeros(rms.size, dtype=float)

    bar_starts = np.arange(0, beat_times.size, meter, dtype=int)
    if bar_starts.size < 2:
        boundaries_ms = [0, duration_ms]
    else:
        bar_features: list[np.ndarray] = []
        bar_times: list[int] = []
        for bar_index, beat_index in enumerate(bar_starts):
            start_frame = int(beat_frames[beat_index])
            next_index = min(beat_index + meter, beat_frames.size - 1)
            end_frame = max(start_frame + 1, int(beat_frames[next_index]))
            end_frame = min(end_frame, rms.size)
            start_frame = min(start_frame, max(0, end_frame - 1))
            chroma_end = min(end_frame, chroma.shape[1])
            chroma_start = min(start_frame, max(0, chroma_end - 1))
            feature = np.concatenate(
                [
                    np.mean(chroma[:, chroma_start:chroma_end], axis=1),
                    [float(np.mean(rms[start_frame:end_frame]))],
                    [float(np.mean(centroid[start_frame:end_frame])) / max(sample_rate, 1)],
                ]
            )
            bar_features.append(np.nan_to_num(feature))
            bar_times.append(max(0, round(float(beat_times[beat_index]) * 1000)))

        features = np.asarray(bar_features)
        scale = np.std(features, axis=0)
        scaled = (features - np.mean(features, axis=0)) / np.where(scale > 1e-8, scale, 1)
        novelty = np.linalg.norm(np.diff(scaled, axis=0), axis=1)
        candidates = list(np.argsort(novelty)[::-1])
        selected = {0, len(bar_times)}
        target_sections = max(1, min(10, round(duration_ms / 45_000)))
        for raw_index in candidates:
            boundary = int(raw_index) + 1
            if all(abs(boundary - existing) >= 2 for existing in selected):
                selected.add(boundary)
            if len(selected) >= target_sections + 1:
                break
        # Long uniform passages still need manageable, bar-aligned editing ranges.
        max_bars = 16
        for start in range(0, len(bar_times), max_bars):
            selected.add(start)
        selected.add(len(bar_times))
        boundaries_ms = []
        for boundary in sorted(selected):
            if boundary <= 0:
                boundaries_ms.append(0)
            elif boundary >= len(bar_times):
                boundaries_ms.append(duration_ms)
            else:
                boundaries_ms.append(min(duration_ms, bar_times[boundary]))
        boundaries_ms = sorted(set(boundaries_ms))
        if boundaries_ms[-1] != duration_ms:
            boundaries_ms.append(duration_ms)

    global_rms = _normalized(rms)
    section_vectors: list[np.ndarray] = []
    raw_intensities: list[float] = []
    for start_ms, end_ms in zip(boundaries_ms, boundaries_ms[1:]):
        start_frame = int((start_ms / 1000) * sample_rate / HOP_LENGTH)
        end_frame = max(start_frame + 1, int((end_ms / 1000) * sample_rate / HOP_LENGTH))
        end_frame = min(end_frame, rms.size)
        start_frame = min(start_frame, max(0, end_frame - 1))
        raw_intensities.append(float(np.mean(global_rms[start_frame:end_frame])))
        chroma_end = min(end_frame, chroma.shape[1])
        chroma_start = min(start_frame, max(0, chroma_end - 1))
        vector = np.mean(chroma[:, chroma_start:chroma_end], axis=1)
        norm = float(np.linalg.norm(vector))
        section_vectors.append(vector / norm if norm > 1e-9 else vector)

    intensities = _normalized(np.asarray(raw_intensities))
    sections: list[Section] = []
    for index, (start_ms, end_ms) in enumerate(zip(boundaries_ms, boundaries_ms[1:])):
        if end_ms <= start_ms:
            continue
        intensity = float(intensities[index]) if index < intensities.size else 0.5
        previous = float(intensities[index - 1]) if index else None
        sections.append(
            Section(
                id=f"section_{index:03d}",
                start_ms=start_ms,
                end_ms=end_ms,
                label=_section_label(index, len(boundaries_ms) - 1, intensity, previous),
                intensity=max(0.0, min(1.0, intensity)),
            )
        )

    repeat_number = 0
    groups: dict[int, str] = {}
    for left in range(len(sections)):
        for right in range(left + 1, len(sections)):
            duration_left = sections[left].end_ms - sections[left].start_ms
            duration_right = sections[right].end_ms - sections[right].start_ms
            duration_ratio = min(duration_left, duration_right) / max(duration_left, duration_right)
            similarity = float(np.dot(section_vectors[left], section_vectors[right]))
            if duration_ratio >= 0.7 and similarity >= 0.9:
                group = groups.get(left) or groups.get(right)
                if group is None:
                    group = f"repeat_{repeat_number:02d}"
                    repeat_number += 1
                groups[left] = group
                groups[right] = group
    return [
        section.model_copy(update={"repeat_group": groups.get(index)})
        for index, section in enumerate(sections)
    ]


def _source_events(
    envelope: np.ndarray,
    source: str,
) -> list[tuple[int, float, str]]:
    if envelope.size == 0 or float(np.max(envelope)) <= 1e-10:
        return []
    normalized = _normalized(envelope)
    frames = _find_onset_peaks(envelope, minimum_distance=1)
    return [
        (int(frame), float(normalized[int(frame)]), source)
        for frame in np.asarray(frames, dtype=int)
        if 0 <= int(frame) < normalized.size
    ]


def _section_for_time(sections: list[Section], time_ms: int) -> str | None:
    for section in sections:
        if section.start_ms <= time_ms < section.end_ms:
            return section.id
    return sections[-1].id if sections else None


def _candidate_notes(
    librosa: object,
    harmonic: np.ndarray,
    percussive: np.ndarray,
    sample_rate: int,
    onset_envelope: np.ndarray,
    beat_frames: np.ndarray,
    timing_points: list[TimingPoint],
    sections: list[Section],
    duration_ms: int,
    meter: int,
) -> list[CandidateNote]:
    events: list[tuple[int, float, str]] = []
    events.extend(_source_events(onset_envelope, "percussive"))

    try:
        mel = librosa.feature.melspectrogram(
            y=percussive,
            sr=sample_rate,
            n_fft=2048,
            hop_length=HOP_LENGTH,
            n_mels=48,
            power=2.0,
        )
        mel_db = librosa.power_to_db(mel + 1e-12, ref=np.max)
        bands = ((0, 12, "low"), (12, 32, "mid"), (32, 48, "high"))
        for start, end, source in bands:
            envelope = librosa.onset.onset_strength(
                S=mel_db[start:end],
                sr=sample_rate,
                hop_length=HOP_LENGTH,
                aggregate=np.mean,
            )
            events.extend(_source_events(envelope, source))
    except Exception:
        pass

    try:
        harmonic_envelope = librosa.onset.onset_strength(
            y=harmonic,
            sr=sample_rate,
            hop_length=HOP_LENGTH,
        )
        events.extend(_source_events(harmonic_envelope, "harmonic"))
    except Exception:
        harmonic_envelope = np.asarray([], dtype=float)

    normalized_percussive = _normalized(onset_envelope)
    for frame in np.asarray(beat_frames, dtype=int):
        strength = float(normalized_percussive[frame]) if 0 <= frame < normalized_percussive.size else 0.5
        events.append((int(frame), max(0.3, strength), "beat"))

    beat_map = _BeatMap(timing_points)
    by_key: dict[tuple[str, int], CandidateNote] = {}
    source_priority = {"beat": 0, "harmonic": 1, "low": 2, "mid": 3, "high": 4, "percussive": 5}
    events.sort(key=lambda event: (event[0], source_priority.get(event[2], 99)))
    harmonic_times = [
        float(librosa.frames_to_time(frame, sr=sample_rate, hop_length=HOP_LENGTH)) * 1000
        for frame, _, source in events
        if source == "harmonic"
    ]

    for frame, strength, source in events:
        raw_ms = max(
            0,
            round(
                float(librosa.frames_to_time(frame, sr=sample_rate, hop_length=HOP_LENGTH))
                * 1000
            ),
        )
        if raw_ms > duration_ms:
            continue
        raw_beat = max(0.0, beat_map.time_to_beat(raw_ms))
        snapped_beat = round(raw_beat * 4) / 4
        snapped_ms = max(0, min(duration_ms, round(beat_map.beat_to_time(snapped_beat))))
        active_entry = beat_map._entry_for_time(raw_ms)
        quarter_ms = 15_000 / active_entry.point.bpm
        snap_error = abs(snapped_ms - raw_ms)
        timing_fit = max(0.0, 1.0 - snap_error / max(quarter_ms, 1.0))
        confidence = max(0.0, min(1.0, 0.68 * strength + 0.32 * timing_fit))
        sustain_ms = 0
        if source == "harmonic" and strength >= 0.4 and harmonic_times:
            next_times = [time for time in harmonic_times if time > raw_ms + 80]
            gap = (next_times[0] - raw_ms) if next_times else 0
            if gap >= 300:
                sustain_ms = round(min(2_000, gap * 0.72))
        identifier_source = f"{source}:{raw_ms}:{snapped_ms}".encode()
        identifier = "candidate_" + hashlib.sha1(identifier_source).hexdigest()[:16]
        candidate = CandidateNote(
            id=identifier,
            raw_time_ms=raw_ms,
            snapped_time_ms=snapped_ms,
            beat=round(snapped_beat, 6),
            bar=max(0, int(snapped_beat // meter)),
            subdivision=4,
            strength=max(0.0, min(1.0, strength)),
            confidence=confidence,
            source=source,
            sustain_ms=max(0, sustain_ms),
            section_id=_section_for_time(sections, snapped_ms),
        )
        key = (source, snapped_ms)
        existing = by_key.get(key)
        if existing is None or candidate.confidence > existing.confidence:
            by_key[key] = candidate

    limit = max(256, math.ceil(duration_ms / 1000) * 16)
    candidates = sorted(
        by_key.values(),
        key=lambda note: (note.snapped_time_ms, note.raw_time_ms, note.source, note.id),
    )
    if len(candidates) > limit:
        strongest = sorted(
            candidates,
            key=lambda note: (-note.confidence, note.snapped_time_ms, note.id),
        )[:limit]
        candidates = sorted(
            strongest,
            key=lambda note: (note.snapped_time_ms, note.raw_time_ms, note.source, note.id),
        )
    return candidates


def analyze_audio(
    path: Path,
    audio_sha256: str,
    progress: ProgressCallback | None = None,
    *,
    checkpoint_directory: Path | None = None,
    analyzer_version: str | None = None,
) -> AnalysisResult:
    path = Path(path)
    if not path.is_file():
        raise AudioAnalysisError("Audio file is missing")
    try:
        import librosa
    except Exception as exc:
        raise AudioAnalysisError("librosa is unavailable") from exc

    effective_version = analyzer_version or config.ANALYZER_VERSION
    cache = (
        _AnalysisCheckpointCache(
            checkpoint_directory,
            audio_sha256,
            effective_version,
            progress,
        )
        if checkpoint_directory is not None
        else None
    )
    warnings: list[str] = []

    _progress(progress, 5, "正在解码音频")
    decoded = cache.load("decode", progress_value=6) if cache else None
    if decoded is not None:
        try:
            y = np.asarray(decoded["y"], dtype=np.float32)
            sample_rate = int(_checkpoint_scalar(decoded, "sample_rate"))
            if (
                y.ndim != 1
                or y.size == 0
                or sample_rate != ANALYSIS_SAMPLE_RATE
                or not bool(np.all(np.isfinite(y)))
            ):
                raise ValueError("invalid decoded audio")
        except (KeyError, TypeError, ValueError, OverflowError):
            if cache:
                cache.reject("decode", progress_value=6)
            decoded = None
    if decoded is None:
        try:
            y, sample_rate = librosa.load(
                path,
                sr=ANALYSIS_SAMPLE_RATE,
                mono=True,
                dtype=np.float32,
                res_type="soxr_hq",
            )
        except Exception as exc:
            raise AudioAnalysisError(f"Audio decode failed: {exc}") from exc
        y = _compact_audio(np.nan_to_num(np.asarray(y, dtype=np.float32)))
        if cache:
            cache.save(
                "decode",
                {
                    "y": np.asarray(y, dtype=np.float16),
                    "sample_rate": np.asarray(sample_rate, dtype=np.int32),
                },
                progress_value=15,
            )
        _progress(progress, 16, "音频解码完成")
    else:
        _progress(progress, 16, "已复用音频解码检查点")

    duration_ms = round(y.size / max(sample_rate, 1) * 1000)
    if y.size < sample_rate // 4 or duration_ms <= 0:
        raise AudioAnalysisError("Audio is empty or too short to analyze")
    if float(np.max(np.abs(y))) <= 1e-8:
        raise AudioAnalysisError("Audio contains only silence")

    _progress(progress, 18, "正在分离节奏与和声")
    separated = cache.load("hpss", progress_value=19) if cache else None
    hpss_fallback = False
    if separated is not None:
        try:
            harmonic = np.asarray(separated["harmonic"], dtype=np.float32)
            percussive = np.asarray(separated["percussive"], dtype=np.float32)
            hpss_fallback = bool(int(_checkpoint_scalar(separated, "fallback_used")))
            if (
                harmonic.shape != y.shape
                or percussive.shape != y.shape
                or not bool(np.all(np.isfinite(harmonic)))
                or not bool(np.all(np.isfinite(percussive)))
            ):
                raise ValueError("invalid HPSS arrays")
        except (KeyError, TypeError, ValueError, OverflowError):
            if cache:
                cache.reject("hpss", progress_value=19)
            separated = None
    if separated is None:
        try:
            harmonic, percussive = librosa.effects.hpss(y)
        except Exception:
            harmonic, percussive = y.copy(), y.copy()
            hpss_fallback = True
        harmonic = _compact_audio(np.nan_to_num(harmonic))
        percussive = _compact_audio(np.nan_to_num(percussive))
        if cache:
            cache.save(
                "hpss",
                {
                    "harmonic": np.asarray(harmonic, dtype=np.float16),
                    "percussive": np.asarray(percussive, dtype=np.float16),
                    "fallback_used": np.asarray(int(hpss_fallback), dtype=np.int8),
                },
                progress_value=31,
            )
        _progress(progress, 32, "节奏与和声分离完成")
    else:
        _progress(progress, 32, "已复用 HPSS 检查点")
    if hpss_fallback:
        warnings.append("HPSS 分离失败，已使用完整音频进行节拍分析。")

    _progress(progress, 34, "正在提取 onset")
    onset = cache.load("onset", progress_value=35) if cache else None
    if onset is not None:
        try:
            onset_envelope = np.asarray(onset["onset_envelope"], dtype=np.float32)
            maximum_frames = math.ceil(y.size / HOP_LENGTH) + 4
            if (
                onset_envelope.ndim != 1
                or onset_envelope.size < 2
                or onset_envelope.size > maximum_frames
                or not bool(np.all(np.isfinite(onset_envelope)))
            ):
                raise ValueError("invalid onset envelope")
        except (KeyError, TypeError, ValueError, OverflowError):
            if cache:
                cache.reject("onset", progress_value=35)
            onset = None
    if onset is None:
        try:
            onset_envelope = librosa.onset.onset_strength(
                y=percussive,
                sr=sample_rate,
                hop_length=HOP_LENGTH,
                aggregate=np.median,
            )
            onset_envelope = np.nan_to_num(
                np.asarray(onset_envelope, dtype=np.float32),
            )
        except Exception as exc:
            raise AudioAnalysisError(f"Onset detection failed: {exc}") from exc
        if cache:
            cache.save(
                "onset",
                {"onset_envelope": onset_envelope},
                progress_value=43,
            )
        _progress(progress, 44, "Onset 提取完成")
    else:
        _progress(progress, 44, "已复用 onset 检查点")

    _progress(progress, 45, "正在检测节拍")
    beat_checkpoint = cache.load("beat", progress_value=46) if cache else None
    beat_fallback = False
    if beat_checkpoint is not None:
        try:
            detected_tempo = float(_checkpoint_scalar(beat_checkpoint, "detected_tempo"))
            beat_frames = np.asarray(beat_checkpoint["beat_frames"], dtype=int)
            beat_fallback = bool(
                int(_checkpoint_scalar(beat_checkpoint, "fallback_used"))
            )
            if (
                not math.isfinite(detected_tempo)
                or not 20 <= detected_tempo <= 400
                or beat_frames.ndim != 1
                or beat_frames.size < 1
                or bool(np.any(beat_frames < 0))
                or bool(np.any(beat_frames >= onset_envelope.size))
                or bool(np.any(np.diff(beat_frames) <= 0))
            ):
                raise ValueError("invalid beat checkpoint")
        except (KeyError, TypeError, ValueError, OverflowError):
            if cache:
                cache.reject("beat", progress_value=46)
            beat_checkpoint = None
    if beat_checkpoint is None:
        try:
            detected_tempo, beat_frames = _estimate_tempo_and_beats(
                onset_envelope,
                sample_rate,
            )
        except Exception as exc:
            raise AudioAnalysisError(f"Beat detection failed: {exc}") from exc
        beat_times = np.asarray(
            librosa.frames_to_time(
                beat_frames,
                sr=sample_rate,
                hop_length=HOP_LENGTH,
            ),
            dtype=float,
        )
        if beat_times.size < 2:
            onset_frames = _find_onset_peaks(onset_envelope, minimum_distance=1)
            first_time = (
                float(
                    librosa.frames_to_time(
                        onset_frames[0],
                        sr=sample_rate,
                        hop_length=HOP_LENGTH,
                    )
                )
                if onset_frames.size
                else 0.0
            )
            interval = 60.0 / detected_tempo
            beat_times = np.arange(
                first_time,
                duration_ms / 1000 + interval / 2,
                interval,
            )
            beat_frames = np.asarray(
                librosa.time_to_frames(
                    beat_times,
                    sr=sample_rate,
                    hop_length=HOP_LENGTH,
                ),
                dtype=int,
            )
            beat_fallback = True
        beat_frames = np.unique(
            np.clip(beat_frames, 0, max(0, onset_envelope.size - 1))
        )
        if cache:
            cache.save(
                "beat",
                {
                    "detected_tempo": np.asarray(detected_tempo, dtype=np.float64),
                    "beat_frames": np.asarray(beat_frames, dtype=np.int32),
                    "fallback_used": np.asarray(int(beat_fallback), dtype=np.int8),
                },
                progress_value=50,
            )
        _progress(progress, 51, "节拍检测完成")
    else:
        _progress(progress, 51, "已复用节拍检查点")
    beat_times = np.asarray(
        librosa.frames_to_time(
            beat_frames,
            sr=sample_rate,
            hop_length=HOP_LENGTH,
        ),
        dtype=float,
    )
    if beat_fallback:
        warnings.append("检测到的节拍不足，已使用估计 BPM 补全拍网格。")

    onset_normalized = _normalized(onset_envelope)
    strengths = np.asarray(
        [
            onset_normalized[frame] if 0 <= frame < onset_normalized.size else 0.0
            for frame in beat_frames
        ],
        dtype=float,
    )
    confidence = _tempo_confidence(beat_times, strengths, duration_ms / 1000)
    timing_points = _timing_segments(beat_times, detected_tempo, confidence)
    bpm = timing_points[0].bpm
    offset_ms = timing_points[0].offset_ms
    meter = 4
    beats = _beat_points(beat_times, onset_envelope, beat_frames, meter)
    if len(timing_points) > 1:
        warnings.append("检测到可能的速度变化，请试听节拍器并确认 timing anchors。")
    if confidence < 0.62:
        warnings.append("节拍置信度偏低，生成谱面前请人工确认 BPM 与 offset。")

    _progress(progress, 52, "正在识别段落")
    sections = _build_sections(
        librosa,
        y,
        harmonic,
        sample_rate,
        beat_frames,
        beat_times,
        duration_ms,
        meter,
    )
    _progress(progress, 68, "正在提取多频段候选音符")
    candidates = _candidate_notes(
        librosa,
        harmonic,
        percussive,
        sample_rate,
        onset_envelope,
        beat_frames,
        timing_points,
        sections,
        duration_ms,
        meter,
    )
    if not candidates:
        warnings.append("没有检测到可靠的音符候选。")

    _progress(progress, 90, "正在生成波形摘要")
    result = AnalysisResult(
        analyzer_version=effective_version,
        audio_sha256=audio_sha256,
        sample_rate=sample_rate,
        duration_ms=duration_ms,
        bpm=round(bpm, 6),
        bpm_candidates=[
            round(max(2.0, bpm / 2), 6),
            round(bpm, 6),
            round(min(1000.0, bpm * 2), 6),
        ],
        offset_ms=offset_ms,
        meter=meter,
        confidence=confidence,
        needs_confirmation=confidence < 0.62 or len(timing_points) > 1,
        beats=beats,
        timing_points=timing_points,
        sections=sections,
        candidates=candidates,
        waveform_peaks=_waveform_peaks(y),
        warnings=warnings,
    )
    _progress(progress, 100, "分析完成")
    return result


def _beats_from_map(beat_map: _BeatMap, duration_ms: int, meter: int) -> list[BeatPoint]:
    first_visible = max(0, math.ceil(beat_map.time_to_beat(0) - 1e-9))
    last_visible = math.floor(beat_map.time_to_beat(duration_ms) + 1e-9)
    points: list[BeatPoint] = []
    for absolute_beat in range(first_visible, last_visible + 1):
        time_ms = round(beat_map.beat_to_time(absolute_beat))
        if 0 <= time_ms <= duration_ms:
            points.append(
                BeatPoint(
                    index=len(points),
                    time_ms=time_ms,
                    strength=0.5,
                    downbeat=absolute_beat % meter == 0,
                )
            )
    return points


def apply_timing_update(result: AnalysisResult, update: TimingUpdate) -> AnalysisResult:
    primary = TimingPoint(
        offset_ms=update.offset_ms,
        bpm=update.bpm,
        meter=update.meter,
        confidence=1.0 if update.confirmed else result.confidence,
        source="manual",
    )
    extras = [
        point.model_copy(update={"source": "manual"})
        for point in update.timing_points
        if point.offset_ms > primary.offset_ms
    ]
    by_offset = {primary.offset_ms: primary}
    for point in extras:
        by_offset[point.offset_ms] = point
    timing_points = [by_offset[offset] for offset in sorted(by_offset)]
    beat_map = _BeatMap(timing_points)

    candidates: list[CandidateNote] = []
    for candidate in result.candidates:
        beat = max(0.0, beat_map.time_to_beat(candidate.raw_time_ms))
        snapped_beat = round(beat * candidate.subdivision) / candidate.subdivision
        snapped_ms = max(
            0,
            min(result.duration_ms, round(beat_map.beat_to_time(snapped_beat))),
        )
        candidates.append(
            candidate.model_copy(
                update={
                    "beat": round(snapped_beat, 6),
                    "bar": max(0, int(snapped_beat // update.meter)),
                    "snapped_time_ms": snapped_ms,
                    "section_id": _section_for_time(result.sections, snapped_ms),
                }
            )
        )

    warnings = [
        warning
        for warning in result.warnings
        if "置信度偏低" not in warning and "速度变化" not in warning
    ]
    if not update.confirmed:
        warnings.append("Timing 尚未确认。")
    return result.model_copy(
        update={
            "bpm": update.bpm,
            "bpm_candidates": [
                max(2.0, update.bpm / 2),
                update.bpm,
                min(1000.0, update.bpm * 2),
            ],
            "offset_ms": update.offset_ms,
            "meter": update.meter,
            "confidence": 1.0 if update.confirmed else result.confidence,
            "needs_confirmation": not update.confirmed,
            "timing_points": timing_points,
            "beats": _beats_from_map(beat_map, result.duration_ms, update.meter),
            "candidates": candidates,
            "warnings": warnings,
        }
    )
