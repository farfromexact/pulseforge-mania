from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
import math
from typing import Iterable

from ..models import AnalysisResult, BeatPosition, TimingPoint


MAX_BEAT_DENOMINATOR = 192


def _fraction_from_number(value: int | float | Decimal | Fraction) -> Fraction:
    if isinstance(value, Fraction):
        return value
    if isinstance(value, Decimal):
        return Fraction(value)
    if isinstance(value, int):
        return Fraction(value, 1)
    return Fraction(Decimal(str(value))).limit_denominator(MAX_BEAT_DENOMINATOR)


def as_fraction(value: BeatPosition | int | float | Decimal | Fraction) -> Fraction:
    if isinstance(value, BeatPosition):
        return Fraction(value.numerator, value.denominator)
    return _fraction_from_number(value)


def beat_position(value: BeatPosition | int | float | Decimal | Fraction) -> BeatPosition:
    fraction = as_fraction(value).limit_denominator(MAX_BEAT_DENOMINATOR)
    if fraction < 0:
        raise ValueError("beat positions cannot be negative")
    return BeatPosition(numerator=fraction.numerator, denominator=fraction.denominator)


def quantize_beat(
    value: BeatPosition | int | float | Decimal | Fraction,
    slots_per_beat: int,
) -> Fraction:
    if slots_per_beat <= 0:
        raise ValueError("slots_per_beat must be positive")
    raw = as_fraction(value)
    scaled = raw * slots_per_beat
    if scaled >= 0:
        rounded = (scaled.numerator * 2 + scaled.denominator) // (
            2 * scaled.denominator
        )
    else:
        rounded = -(
            ((-scaled).numerator * 2 + (-scaled).denominator)
            // (2 * (-scaled).denominator)
        )
    return Fraction(rounded, slots_per_beat)


def subdivision_slots(subdivision: int) -> int:
    """Return grid slots per quarter-note beat for osu-style subdivisions."""

    mapping = {4: 1, 8: 2, 12: 3, 16: 4, 24: 6, 32: 8}
    try:
        return mapping[subdivision]
    except KeyError as exc:
        raise ValueError(f"unsupported subdivision: {subdivision}") from exc


def _round_fraction(value: Fraction) -> int:
    if value >= 0:
        return (value.numerator * 2 + value.denominator) // (2 * value.denominator)
    positive = -value
    return -(
        (positive.numerator * 2 + positive.denominator) // (2 * positive.denominator)
    )


@dataclass(frozen=True, slots=True)
class TimingSegment:
    start_ms: int
    start_beat: Fraction
    bpm: Fraction
    meter: int

    @property
    def milliseconds_per_beat(self) -> Fraction:
        return Fraction(60_000, 1) / self.bpm


@dataclass(frozen=True, slots=True)
class GridPosition:
    beat: Fraction
    time_ms: int
    phase_slot: int


class TimingMap:
    """Piecewise tempo map with an exact rational internal beat domain.

    ``TimingPoint`` does not carry an explicit global beat index.  We therefore
    integrate beats between sorted timing anchors.  The first timing point is
    beat zero, matching osu!'s uninherited timing-point convention.
    """

    def __init__(self, timing_points: Iterable[TimingPoint]) -> None:
        points = list(timing_points)
        if not points:
            raise ValueError("at least one timing point is required")

        indexed = sorted(enumerate(points), key=lambda item: (item[1].offset_ms, item[0]))
        deduplicated: list[TimingPoint] = []
        for _, point in indexed:
            if deduplicated and point.offset_ms == deduplicated[-1].offset_ms:
                deduplicated[-1] = point
            else:
                deduplicated.append(point)

        segments: list[TimingSegment] = []
        cumulative_beat = Fraction(0, 1)
        previous: TimingPoint | None = None
        for point in deduplicated:
            if previous is not None:
                elapsed_ms = point.offset_ms - previous.offset_ms
                cumulative_beat += (
                    Fraction(elapsed_ms, 60_000)
                    * _fraction_from_number(previous.bpm)
                )
            segments.append(
                TimingSegment(
                    start_ms=point.offset_ms,
                    start_beat=cumulative_beat,
                    bpm=_fraction_from_number(point.bpm),
                    meter=point.meter,
                )
            )
            previous = point

        self.segments = tuple(segments)
        self._start_times = tuple(segment.start_ms for segment in segments)
        self._start_beats = tuple(segment.start_beat for segment in segments)

    @classmethod
    def from_analysis(cls, analysis: AnalysisResult) -> "TimingMap":
        points = analysis.timing_points or [
            TimingPoint(
                offset_ms=analysis.offset_ms,
                bpm=analysis.bpm,
                meter=analysis.meter,
                confidence=analysis.confidence,
                source="detected",
            )
        ]
        return cls(points)

    def time_to_beat(self, time_ms: int) -> Fraction:
        segment = self.segment_at_time(time_ms)
        return segment.start_beat + (
            Fraction(time_ms - segment.start_ms, 60_000) * segment.bpm
        )

    def segment_at_time(self, time_ms: int) -> TimingSegment:
        index = max(0, bisect_right(self._start_times, time_ms) - 1)
        return self.segments[index]

    def quantize_beat_at_time(
        self,
        beat: BeatPosition | int | float | Decimal | Fraction,
        time_ms: int,
        slots_per_beat: int,
    ) -> Fraction:
        """Quantize against the active redline's local beat phase."""

        segment = self.segment_at_time(time_ms)
        local_beat = as_fraction(beat) - segment.start_beat
        return segment.start_beat + quantize_beat(local_beat, slots_per_beat)

    def grid_positions(
        self,
        start_ms: int,
        end_ms: int,
        slots_per_beat: int,
    ) -> list[GridPosition]:
        """Return a grid whose phase restarts at every uninherited redline.

        osu! treats each redline offset as the origin of its beat subdivision.
        The scalar beat domain remains continuous for exact round trips, while
        the enumerated grid is local to each timing segment.
        """

        if end_ms < start_ms:
            raise ValueError("end_ms must be greater than or equal to start_ms")
        if slots_per_beat <= 0:
            raise ValueError("slots_per_beat must be positive")

        positions: list[GridPosition] = []
        for index, segment in enumerate(self.segments):
            next_start = (
                self.segments[index + 1].start_ms
                if index + 1 < len(self.segments)
                else None
            )
            active_start = start_ms
            if index > 0:
                active_start = max(active_start, segment.start_ms)
            active_end = end_ms
            if next_start is not None:
                active_end = min(active_end, next_start)
            if active_end < active_start:
                continue

            local_start = (
                Fraction(active_start - segment.start_ms, 60_000)
                * segment.bpm
            )
            local_end = (
                Fraction(active_end - segment.start_ms, 60_000)
                * segment.bpm
            )
            first_slot = math.ceil(local_start * slots_per_beat)
            last_slot = math.floor(local_end * slots_per_beat)
            for slot_index in range(first_slot, last_slot + 1):
                local_beat = Fraction(slot_index, slots_per_beat)
                beat = segment.start_beat + local_beat
                if beat < 0:
                    continue
                time_ms = segment.start_ms + _round_fraction(
                    local_beat * segment.milliseconds_per_beat
                )
                if not start_ms <= time_ms <= end_ms:
                    continue
                # The next timing segment owns its anchor, even when the
                # previous segment would round a nearby slot to that time.
                if next_start is not None and time_ms >= next_start:
                    continue
                if index > 0 and time_ms < segment.start_ms:
                    continue
                positions.append(
                    GridPosition(
                        beat=beat,
                        time_ms=time_ms,
                        phase_slot=slot_index % slots_per_beat,
                    )
                )
        return positions

    def beat_to_time(self, beat: BeatPosition | int | float | Fraction) -> int:
        target = as_fraction(beat)
        index = max(0, bisect_right(self._start_beats, target) - 1)
        segment = self.segments[index]
        elapsed = (target - segment.start_beat) * segment.milliseconds_per_beat
        return segment.start_ms + _round_fraction(elapsed)

    def meter_at_beat(self, beat: BeatPosition | int | float | Fraction) -> int:
        target = as_fraction(beat)
        index = max(0, bisect_right(self._start_beats, target) - 1)
        return self.segments[index].meter

    def bar_index(self, beat: BeatPosition | int | float | Fraction) -> int:
        target = as_fraction(beat)
        index = max(0, bisect_right(self._start_beats, target) - 1)
        segment = self.segments[index]
        local = target - segment.start_beat
        return max(0, int(segment.start_beat // segment.meter + local // segment.meter))
