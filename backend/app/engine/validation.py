from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable

from ..models import AnalysisResult, Chart, ChartNote, LockedRange, QualityReport
from .quality import build_quality_report
from .timing import TimingMap, beat_position


class ChartValidationError(ValueError):
    def __init__(self, errors: Iterable[str]) -> None:
        self.errors = tuple(errors)
        super().__init__("; ".join(self.errors))


@dataclass(slots=True)
class _RepairState:
    repairs: list[str]
    errors: list[str]
    warnings: list[str]


def _note_is_locked(note: ChartNote, ranges: Iterable[LockedRange]) -> bool:
    if note.locked:
        return True
    note_end = note.end_time_ms if note.end_time_ms is not None else note.time_ms + 1
    return any(
        note.time_ms < locked.end_ms and note_end > locked.start_ms
        for locked in ranges
    )


def _repair_basic_notes(
    chart: Chart,
    analysis: AnalysisResult,
    state: _RepairState,
) -> list[ChartNote]:
    timing = TimingMap.from_analysis(analysis)
    result: list[ChartNote] = []
    seen: dict[tuple[int, int], ChartNote] = {}

    ordered = sorted(
        chart.notes,
        key=lambda note: (
            note.time_ms,
            note.lane,
            not _note_is_locked(note, chart.locked_ranges),
            note.id,
        ),
    )
    for note in ordered:
        locked = _note_is_locked(note, chart.locked_ranges)
        if note.lane >= chart.profile.keys:
            message = f"Note {note.id} uses lane {note.lane}, outside {chart.profile.keys}K."
            if locked:
                state.errors.append(message)
                result.append(note)
            else:
                state.repairs.append(f"Removed out-of-range note {note.id}.")
            continue
        if note.time_ms > analysis.duration_ms:
            message = f"Note {note.id} starts after the audio ends."
            if locked:
                state.errors.append(message)
                result.append(note)
            else:
                state.repairs.append(f"Removed post-audio note {note.id}.")
            continue

        repaired = note
        if note.end_time_ms is not None:
            if note.end_time_ms > analysis.duration_ms:
                if locked:
                    state.errors.append(
                        f"Locked LN {note.id} ends after the audio ends."
                    )
                else:
                    end_time_ms = analysis.duration_ms
                    if end_time_ms - note.time_ms < 50:
                        repaired = note.model_copy(
                            update={"end_time_ms": None, "end_beat": None}
                        )
                        state.repairs.append(
                            f"Converted clipped short LN {note.id} to a tap."
                        )
                    else:
                        repaired = note.model_copy(
                            update={
                                "end_time_ms": end_time_ms,
                                "end_beat": beat_position(
                                    timing.time_to_beat(end_time_ms)
                                ),
                            }
                        )
                        state.repairs.append(
                            f"Clamped LN {note.id} to the audio duration."
                        )
            if (
                repaired.end_time_ms is not None
                and repaired.end_time_ms - repaired.time_ms < 50
            ):
                if locked:
                    state.errors.append(f"Locked LN {note.id} is shorter than 50 ms.")
                else:
                    repaired = repaired.model_copy(
                        update={"end_time_ms": None, "end_beat": None}
                    )
                    state.repairs.append(f"Converted short LN {note.id} to a tap.")

        identity = (repaired.time_ms, repaired.lane)
        prior = seen.get(identity)
        if prior is not None:
            prior_locked = _note_is_locked(prior, chart.locked_ranges)
            if prior_locked and locked:
                state.errors.append(
                    f"Locked duplicate notes share lane {repaired.lane} at "
                    f"{repaired.time_ms} ms."
                )
                result.append(repaired)
            elif locked:
                result.remove(prior)
                result.append(repaired)
                seen[identity] = repaired
                state.repairs.append(f"Removed duplicate note {prior.id}.")
            else:
                state.repairs.append(f"Removed duplicate note {repaired.id}.")
            continue

        seen[identity] = repaired
        result.append(repaired)
    return result


def _repair_ln_collisions(
    notes: list[ChartNote],
    chart: Chart,
    analysis: AnalysisResult,
    state: _RepairState,
) -> list[ChartNote]:
    timing = TimingMap.from_analysis(analysis)
    result: list[ChartNote] = []
    active_index: list[int | None] = [None] * chart.profile.keys
    for note in sorted(notes, key=lambda value: (value.time_ms, value.lane, value.id)):
        if not (0 <= note.lane < chart.profile.keys):
            result.append(note)
            continue
        index = active_index[note.lane]
        if index is not None:
            active = result[index]
            if active.end_time_ms is not None and note.time_ms < active.end_time_ms:
                active_locked = _note_is_locked(active, chart.locked_ranges)
                note_locked = _note_is_locked(note, chart.locked_ranges)
                if active_locked and note_locked:
                    state.errors.append(
                        f"Locked note {note.id} overlaps locked LN {active.id}."
                    )
                elif note_locked:
                    if note.time_ms - active.time_ms >= 50:
                        shortened = active.model_copy(
                            update={
                                "end_time_ms": note.time_ms,
                                "end_beat": beat_position(
                                    timing.time_to_beat(note.time_ms)
                                ),
                            }
                        )
                    else:
                        shortened = active.model_copy(
                            update={"end_time_ms": None, "end_beat": None}
                        )
                    result[index] = shortened
                    state.repairs.append(
                        f"Shortened LN {active.id} before locked note {note.id}."
                    )
                    active_index[note.lane] = None
                else:
                    state.repairs.append(
                        f"Removed note {note.id} inside active LN {active.id}."
                    )
                    continue

        result.append(note)
        if note.end_time_ms is not None:
            active_index[note.lane] = len(result) - 1
        elif (
            active_index[note.lane] is not None
            and result[active_index[note.lane]].end_time_ms is not None
            and note.time_ms >= result[active_index[note.lane]].end_time_ms
        ):
            active_index[note.lane] = None
    return result


def _fill_empty_lanes(
    notes: list[ChartNote],
    chart: Chart,
    state: _RepairState,
) -> list[ChartNote]:
    valid = [note for note in notes if 0 <= note.lane < chart.profile.keys]
    distribution = Counter(note.lane for note in valid)
    missing = [lane for lane in range(chart.profile.keys) if distribution[lane] == 0]
    if not missing:
        return notes
    if len(valid) < chart.profile.keys:
        state.errors.append(
            f"Chart has {len(valid)} notes and cannot populate all "
            f"{chart.profile.keys} lanes."
        )
        return notes

    result = list(notes)
    used_ids: set[str] = set()
    for target_lane in missing:
        candidates = [
            (index, note)
            for index, note in enumerate(result)
            if note.id not in used_ids
            and 0 <= note.lane < chart.profile.keys
            and distribution[note.lane] > 1
            and not _note_is_locked(note, chart.locked_ranges)
            and note.end_time_ms is None
        ]
        if not candidates:
            state.errors.append(f"Lane {target_lane} is empty and cannot be repaired.")
            continue
        index, note = max(
            candidates,
            key=lambda item: (
                distribution[item[1].lane],
                -item[1].time_ms,
                item[1].id,
            ),
        )
        result[index] = note.model_copy(update={"lane": target_lane})
        used_ids.add(note.id)
        distribution[note.lane] -= 1
        distribution[target_lane] += 1
        state.repairs.append(
            f"Moved note {note.id} from lane {note.lane} to empty lane {target_lane}."
        )
    return result


def _repair_oversized_chords(
    notes: list[ChartNote],
    chart: Chart,
    state: _RepairState,
) -> list[ChartNote]:
    by_time: dict[int, list[ChartNote]] = {}
    for note in notes:
        by_time.setdefault(note.time_ms, []).append(note)
    removed: set[str] = set()
    for time_ms, chord in sorted(by_time.items()):
        if len(chord) <= chart.profile.max_chord_size:
            continue
        locked = [
            note
            for note in chord
            if _note_is_locked(note, chart.locked_ranges)
        ]
        if len(locked) > chart.profile.max_chord_size:
            state.errors.append(
                f"Locked chord at {time_ms} ms has {len(chord)} notes, above "
                f"the configured size {chart.profile.max_chord_size}."
            )
            continue
        keep_ids = {note.id for note in locked}
        available = chart.profile.max_chord_size - len(keep_ids)
        unlocked = sorted(
            (note for note in chord if note.id not in keep_ids),
            key=lambda note: (note.lane, note.id),
        )
        keep_ids.update(note.id for note in unlocked[:available])
        for note in chord:
            if note.id not in keep_ids:
                removed.add(note.id)
                state.repairs.append(
                    f"Removed note {note.id} from oversized chord at {time_ms} ms."
                )
    return [note for note in notes if note.id not in removed]


def _remaining_hard_errors(
    notes: list[ChartNote],
    chart: Chart,
    analysis: AnalysisResult,
) -> list[str]:
    errors: list[str] = []
    if [point.offset_ms for point in analysis.timing_points] != sorted(
        point.offset_ms for point in analysis.timing_points
    ):
        errors.append("Timing points are not sorted.")

    valid_notes = [
        note for note in notes if 0 <= note.lane < chart.profile.keys
    ]
    identities: set[tuple[int, int]] = set()
    active_until = [-1] * chart.profile.keys
    for note in sorted(valid_notes, key=lambda value: (value.time_ms, value.lane, value.id)):
        identity = (note.time_ms, note.lane)
        if identity in identities:
            errors.append(
                f"Duplicate notes remain on lane {note.lane} at {note.time_ms} ms."
            )
        identities.add(identity)
        if note.time_ms < active_until[note.lane]:
            errors.append(
                f"Note {note.id} remains inside an active LN on lane {note.lane}."
            )
        if note.end_time_ms is not None:
            active_until[note.lane] = max(
                active_until[note.lane], note.end_time_ms
            )
        if note.time_ms > analysis.duration_ms:
            errors.append(f"Note {note.id} remains beyond the audio duration.")

    occupied = {note.lane for note in valid_notes}
    for lane in range(chart.profile.keys):
        if lane not in occupied:
            errors.append(f"Lane {lane} is empty.")
    return errors


def validate_and_repair(chart: Chart, analysis: AnalysisResult) -> Chart:
    state = _RepairState(repairs=[], errors=[], warnings=[])
    if chart.notes != sorted(
        chart.notes, key=lambda note: (note.time_ms, note.lane, note.id)
    ):
        state.repairs.append("Sorted hit objects chronologically.")
    notes = _repair_basic_notes(chart, analysis, state)
    notes = _repair_ln_collisions(notes, chart, analysis, state)
    notes = _repair_oversized_chords(notes, chart, state)
    notes = _fill_empty_lanes(notes, chart, state)
    notes = sorted(notes, key=lambda note: (note.time_ms, note.lane, note.id))
    state.errors.extend(_remaining_hard_errors(notes, chart, analysis))
    quality = build_quality_report(
        notes,
        analysis,
        chart.profile,
        auto_repairs=state.repairs,
        hard_errors=state.errors,
        warnings=state.warnings,
        star_rating=chart.quality.star_rating,
        calculator_version=chart.quality.calculator_version,
    )
    return chart.model_copy(update={"notes": notes, "quality": quality})


def validate_chart(chart: Chart, analysis: AnalysisResult) -> QualityReport:
    """Validate, simulate safe repairs, and return the resulting quality report."""

    return validate_and_repair(chart, analysis).quality
