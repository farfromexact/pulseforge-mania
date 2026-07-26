from __future__ import annotations

import math
from collections import Counter, defaultdict
from fractions import Fraction
from typing import Iterable, Sequence

from ..models import (
    AnalysisResult,
    ChartNote,
    ChartProfile,
    QualityReport,
    SectionMetric,
)
from .timing import TimingMap, as_fraction


def _normalized_entropy(values: Iterable[object]) -> float:
    counts = Counter(values)
    total = sum(counts.values())
    if total <= 1 or len(counts) <= 1:
        return 0.0
    entropy = -sum(
        (count / total) * math.log2(count / total) for count in counts.values()
    )
    return entropy / math.log2(len(counts))


def _peak_nps(notes: Sequence[ChartNote]) -> float:
    if not notes:
        return 0.0
    times = sorted(note.time_ms for note in notes)
    left = 0
    peak = 0
    for right, time_ms in enumerate(times):
        while time_ms - times[left] >= 1_000:
            left += 1
        peak = max(peak, right - left + 1)
    return float(peak)


def _percentile_95(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(len(ordered) * 0.95) - 1)
    return float(ordered[index])


def _hand_balance(lane_distribution: Sequence[int]) -> float:
    keys = len(lane_distribution)
    if not keys:
        return 0.5
    midpoint = keys // 2
    left = float(sum(lane_distribution[:midpoint]))
    right = float(sum(lane_distribution[-midpoint:])) if midpoint else 0.0
    if keys % 2:
        center = lane_distribution[midpoint] / 2
        left += center
        right += center
    return right / (left + right) if left + right else 0.5


def _chord_metrics(notes: Sequence[ChartNote]) -> tuple[float, int]:
    moments = Counter(note.time_ms for note in notes)
    if not moments:
        return 0.0, 0
    chord_moments = sum(1 for count in moments.values() if count > 1)
    return chord_moments / len(moments), max(moments.values())


def _max_jack(notes: Sequence[ChartNote]) -> int:
    moments: dict[int, set[int]] = defaultdict(set)
    for note in notes:
        moments[note.time_ms].add(note.lane)
    last_single: int | None = None
    run = maximum = 0
    for _, lanes in sorted(moments.items()):
        if len(lanes) != 1:
            last_single = None
            run = 0
            continue
        lane = next(iter(lanes))
        run = run + 1 if lane == last_single else 1
        last_single = lane
        maximum = max(maximum, run)
    return maximum


def _rhythm_entropy(notes: Sequence[ChartNote]) -> float:
    unique_beats = sorted({as_fraction(note.beat) for note in notes})
    if len(unique_beats) < 3:
        return 0.0
    intervals = [
        unique_beats[index] - unique_beats[index - 1]
        for index in range(1, len(unique_beats))
    ]
    # Fractions are hashable and avoid float-derived entropy drift.
    return _normalized_entropy(intervals)


def _section_metrics(
    notes: Sequence[ChartNote],
    analysis: AnalysisResult,
) -> list[SectionMetric]:
    result: list[SectionMetric] = []
    for section in analysis.sections:
        section_notes = [
            note
            for note in notes
            if section.start_ms <= note.time_ms < section.end_ms
        ]
        duration_seconds = max(0.001, (section.end_ms - section.start_ms) / 1_000)
        average = len(section_notes) / duration_seconds
        peak = _peak_nps(section_notes)
        chord_ratio, _ = _chord_metrics(section_notes)
        lane_entropy = _normalized_entropy(
            note.lane for note in section_notes
        )
        rhythm_entropy = _rhythm_entropy(section_notes)
        difficulty = min(
            10.0,
            0.5 + average * 1.35 + peak * 0.17 + chord_ratio * 2.2,
        )
        chaos = min(
            100.0,
            (lane_entropy * 50) + (rhythm_entropy * 38) + (chord_ratio * 12),
        )
        result.append(
            SectionMetric(
                section_id=section.id,
                note_count=len(section_notes),
                average_nps=round(average, 4),
                peak_nps=round(peak, 4),
                difficulty_score=round(difficulty, 4),
                chaos_score=round(chaos, 4),
            )
        )
    return result


def build_quality_report(
    notes: Sequence[ChartNote],
    analysis: AnalysisResult,
    profile: ChartProfile,
    *,
    auto_repairs: Iterable[str] = (),
    hard_errors: Iterable[str] = (),
    warnings: Iterable[str] = (),
    star_rating: float | None = None,
    calculator_version: str | None = None,
) -> QualityReport:
    ordered = sorted(notes, key=lambda note: (note.time_ms, note.lane, note.id))
    lane_distribution = [0] * profile.keys
    valid_lanes: list[int] = []
    for note in ordered:
        if 0 <= note.lane < profile.keys:
            lane_distribution[note.lane] += 1
            valid_lanes.append(note.lane)

    duration_seconds = max(0.001, analysis.duration_ms / 1_000)
    average_nps = len(ordered) / duration_seconds
    peak_nps = _peak_nps(ordered)
    chord_ratio, max_chord_size = _chord_metrics(ordered)
    lane_entropy = _normalized_entropy(valid_lanes)
    rhythm_entropy = _rhythm_entropy(ordered)
    max_jack = _max_jack(ordered)

    timing = TimingMap.from_analysis(analysis)
    errors = [
        abs(note.time_ms - timing.beat_to_time(note.beat))
        for note in ordered
        if note.time_ms >= 0
    ]
    p95_error = _percentile_95(errors)

    ln_count = sum(note.end_time_ms is not None for note in ordered)
    ln_ratio = ln_count / len(ordered) if ordered else 0.0
    density_component = average_nps * 1.25 + peak_nps * 0.18
    difficulty_score = min(
        10.0,
        0.35
        + density_component
        + chord_ratio * 2.0
        + ln_ratio * 0.9
        + max(0, max_jack - 1) * 0.18,
    )
    transition_entropy = _normalized_entropy(
        zip(valid_lanes, valid_lanes[1:], strict=False)
    )
    chaos_score = min(
        100.0,
        lane_entropy * 34
        + transition_entropy * 28
        + rhythm_entropy * 30
        + chord_ratio * 8,
    )

    unique_repairs = list(dict.fromkeys(str(value) for value in auto_repairs))
    unique_errors = list(dict.fromkeys(str(value) for value in hard_errors))
    unique_warnings = list(dict.fromkeys(str(value) for value in warnings))
    if p95_error > 12:
        unique_warnings.append(
            f"95th percentile quantization error is {p95_error:.1f} ms."
        )
    if profile.max_nps is not None and peak_nps > profile.max_nps:
        unique_warnings.append(
            f"Peak NPS {peak_nps:.1f} exceeds configured maximum "
            f"{profile.max_nps:.1f}."
        )

    return QualityReport(
        note_count=len(ordered),
        ln_count=ln_count,
        average_nps=round(average_nps, 4),
        peak_nps=round(peak_nps, 4),
        chord_ratio=round(chord_ratio, 6),
        max_chord_size=max_chord_size,
        max_jack=max_jack,
        lane_distribution=lane_distribution,
        hand_balance=round(_hand_balance(lane_distribution), 6),
        lane_entropy=round(lane_entropy, 6),
        rhythm_entropy=round(rhythm_entropy, 6),
        difficulty_score=round(difficulty_score, 4),
        chaos_score=round(chaos_score, 4),
        quantization_error_p95_ms=round(p95_error, 4),
        hard_errors=unique_errors,
        warnings=unique_warnings,
        auto_repairs=unique_repairs,
        section_metrics=_section_metrics(
            ordered,
            analysis,
        ),
        star_rating=star_rating,
        calculator_version=calculator_version,
    )
