from __future__ import annotations

from datetime import datetime, timezone
from fractions import Fraction

import pytest

import backend.app.engine.generator as generator_module
from backend.app.engine import (
    TimingMap,
    beat_position,
    build_quality_report,
    generate_charts,
    regenerate_chart,
    set_locked_range,
    validate_and_repair,
)
from backend.app.models import (
    Adjustment,
    AnalysisResult,
    BeatPoint,
    CandidateNote,
    Chart,
    ChartNote,
    ChartProfile,
    ChartStyle,
    RegenerateRequest,
    Section,
    TimingPoint,
)


def make_analysis(*, timing_points: list[TimingPoint] | None = None) -> AnalysisResult:
    beats = [
        BeatPoint(
            index=index,
            time_ms=index * 500,
            strength=0.72 + (0.2 if index % 4 == 0 else 0),
            downbeat=index % 4 == 0,
        )
        for index in range(48)
    ]
    candidates = [
        CandidateNote(
            id=f"candidate-{index}",
            raw_time_ms=index * 125,
            snapped_time_ms=index * 125,
            beat=index / 4,
            bar=index // 16,
            subdivision=16,
            strength=0.55 + (index % 5) * 0.08,
            confidence=0.9,
            source=("harmonic" if index % 7 == 0 else "percussive"),
            sustain_ms=(750 if index % 7 == 0 else 0),
            section_id=("peak" if index >= 64 else "intro"),
        )
        for index in range(160)
    ]
    return AnalysisResult(
        audio_sha256="a" * 64,
        sample_rate=44_100,
        duration_ms=20_000,
        bpm=120,
        bpm_candidates=[60, 120, 240],
        offset_ms=0,
        meter=4,
        confidence=0.96,
        beats=beats,
        timing_points=timing_points or [TimingPoint(offset_ms=0, bpm=120)],
        sections=[
            Section(
                id="intro",
                start_ms=0,
                end_ms=8_000,
                label="calm",
                intensity=0.35,
            ),
            Section(
                id="peak",
                start_ms=8_000,
                end_ms=20_000,
                label="peak",
                intensity=0.9,
                repeat_group="chorus-a",
            ),
        ],
        candidates=candidates,
        analyzed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


@pytest.mark.parametrize("keys", [4, 7])
def test_generation_is_deterministic_and_populates_each_lane(keys: int) -> None:
    analysis = make_analysis()
    profile = ChartProfile(
        keys=keys,
        difficulty=6,
        chaos=47,
        style=ChartStyle.BALANCED,
        min_subdivision=16,
        ln_ratio=0.2,
        chord_ratio=0.2,
        max_chord_size=3,
        seed=91,
    )

    first = generate_charts("project-a", analysis, profile)[0]
    second = generate_charts("project-a", analysis, profile)[0]

    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert first.id == second.id
    assert first.quality.hard_errors == []
    assert all(count > 0 for count in first.quality.lane_distribution)
    assert all(note.beat.denominator <= 192 for note in first.notes)
    assert {note.lane for note in first.notes} == set(range(keys))


def test_variants_are_repeatable_but_use_distinct_seeds() -> None:
    analysis = make_analysis()
    profile = ChartProfile(seed=12, min_subdivision=16)
    charts = generate_charts("project-a", analysis, profile, variants=3)

    assert [chart.profile.seed for chart in charts] == [12, 13, 14]
    assert len({chart.id for chart in charts}) == 3
    assert charts == generate_charts("project-a", analysis, profile, variants=3)


@pytest.mark.parametrize("keys", [4, 7])
def test_difficulty_increases_note_count_monotonically(keys: int) -> None:
    analysis = make_analysis()
    counts = [
        len(
            generate_charts(
                "project-a",
                analysis,
                ChartProfile(
                    keys=keys,
                    difficulty=difficulty,
                    chaos=35,
                    min_subdivision=16,
                    seed=4,
                ),
            )[0].notes
        )
        for difficulty in range(1, 21)
    ]

    assert counts == sorted(counts)
    assert counts[-1] > counts[0] * 6


@pytest.mark.parametrize("keys", [4, 7])
def test_extreme_difficulty_has_a_distinct_load_ceiling(keys: int) -> None:
    analysis = make_analysis()
    base = ChartProfile(
        keys=keys,
        difficulty=10,
        style=ChartStyle.BALANCED,
        min_subdivision=8,
        max_chord_size=3 if keys == 4 else 4,
        seed=17,
    )
    high = generate_charts(
        "difficulty-ceiling",
        analysis,
        base.model_copy(update={"difficulty": 20}),
    )[0]
    middle = generate_charts("difficulty-ceiling", analysis, base)[0]

    assert high.quality.average_nps > middle.quality.average_nps * 1.8
    assert high.quality.peak_nps > middle.quality.peak_nps * 1.6
    assert high.quality.difficulty_score > middle.quality.difficulty_score
    assert high.quality.target_average_nps > middle.quality.target_average_nps
    assert high.quality.hard_errors == []


def test_phrase_envelope_makes_peak_sections_heavier_than_calm_sections() -> None:
    analysis = make_analysis()
    chart = generate_charts(
        "phrase-envelope",
        analysis,
        ChartProfile(difficulty=15, min_subdivision=8, seed=22),
    )[0]
    sections = {
        metric.section_id: metric for metric in chart.quality.section_metrics
    }

    assert sections["peak"].average_nps > sections["intro"].average_nps * 1.35
    assert sections["peak"].peak_nps > sections["intro"].peak_nps


def test_auto_subdivision_unlocks_local_high_difficulty_bursts() -> None:
    analysis = make_analysis()
    automatic = generate_charts(
        "auto-grid",
        analysis,
        ChartProfile(
            difficulty=20,
            min_subdivision=8,
            auto_subdivision=True,
            chord_ratio=0,
            ln_ratio=0,
            seed=5,
        ),
    )[0]
    fixed = generate_charts(
        "auto-grid",
        analysis,
        ChartProfile(
            difficulty=20,
            min_subdivision=8,
            auto_subdivision=False,
            chord_ratio=0,
            ln_ratio=0,
            seed=5,
        ),
    )[0]

    assert len(automatic.notes) > len(fixed.notes) * 2
    assert any(note.beat.denominator >= 8 for note in automatic.notes)


def test_skill_identities_change_pattern_grammar_not_only_density() -> None:
    analysis = make_analysis()
    common = {
        "difficulty": 20,
        "min_subdivision": 8,
        "max_jack": 12,
        "max_chord_size": 3,
        "seed": 44,
    }
    stream = generate_charts(
        "skill-identity",
        analysis,
        ChartProfile(style=ChartStyle.STREAM, **common),
    )[0]
    chordjack = generate_charts(
        "skill-identity",
        analysis,
        ChartProfile(style=ChartStyle.CHORDJACK, **common),
    )[0]
    ln_flow = generate_charts(
        "skill-identity",
        analysis,
        ChartProfile(style=ChartStyle.LN_FLOW, **common),
    )[0]
    jack = generate_charts(
        "skill-identity",
        analysis,
        ChartProfile(
            style=ChartStyle.JACK,
            chord_ratio=0,
            ln_ratio=0,
            **common,
        ),
    )[0]

    assert chordjack.quality.chord_ratio > stream.quality.chord_ratio * 2
    assert ln_flow.quality.ln_count > stream.quality.ln_count * 3
    assert jack.quality.max_jack >= 4
    assert stream.quality.skill_signature == "stream"
    assert chordjack.quality.fast_overlap_ratio > stream.quality.fast_overlap_ratio


def test_secondary_skill_is_deterministic_and_visible_in_quality_report() -> None:
    analysis = make_analysis()
    profile = ChartProfile(
        difficulty=15,
        style=ChartStyle.STREAM,
        secondary_style=ChartStyle.TECH,
        min_subdivision=16,
        seed=61,
    )
    chart = generate_charts("secondary-skill", analysis, profile)[0]
    repeated = generate_charts("secondary-skill", analysis, profile)[0]
    pure = generate_charts(
        "secondary-skill",
        analysis,
        profile.model_copy(update={"secondary_style": None}),
    )[0]

    assert chart == repeated
    assert chart.quality.skill_signature == "stream + tech"
    assert [
        (note.time_ms, note.lane) for note in chart.notes
    ] != [(note.time_ms, note.lane) for note in pure.notes]


def test_chaos_changes_arrangement_without_changing_density() -> None:
    analysis = make_analysis()
    clean = generate_charts(
        "project-a",
        analysis,
        ChartProfile(difficulty=7, chaos=0, min_subdivision=16, seed=23),
    )[0]
    chaotic = generate_charts(
        "project-a",
        analysis,
        ChartProfile(difficulty=7, chaos=100, min_subdivision=16, seed=23),
    )[0]

    assert len(clean.notes) == len(chaotic.notes)
    assert [
        (note.time_ms, note.lane) for note in clean.notes
    ] != [(note.time_ms, note.lane) for note in chaotic.notes]


def test_percussion_emphasis_selects_source_families_deterministically() -> None:
    analysis = make_analysis()
    percussion_sources = ("percussive", "low", "mid", "high", "beat")
    mixed_candidates: list[CandidateNote] = []
    harmonic_times: set[int] = set()
    percussion_times: set[int] = set()
    for index in range(1, 160, 4):
        time_ms = index * 125
        harmonic_times.add(time_ms)
        mixed_candidates.append(
            CandidateNote(
                id=f"harmonic-{index}",
                raw_time_ms=time_ms,
                snapped_time_ms=time_ms,
                beat=index / 4,
                bar=index // 16,
                subdivision=16,
                strength=1,
                confidence=1,
                source="harmonic",
                sustain_ms=750,
            )
        )
    for family_index, index in enumerate(range(3, 160, 4)):
        time_ms = index * 125
        percussion_times.add(time_ms)
        mixed_candidates.append(
            CandidateNote(
                id=f"percussion-{index}",
                raw_time_ms=time_ms,
                snapped_time_ms=time_ms,
                beat=index / 4,
                bar=index // 16,
                subdivision=16,
                strength=1,
                confidence=1,
                source=percussion_sources[
                    family_index % len(percussion_sources)
                ],
            )
        )
    mixed = analysis.model_copy(update={"candidates": mixed_candidates})
    harmonic_profile = ChartProfile(
        difficulty=4,
        chaos=50,
        min_subdivision=16,
        ln_ratio=0,
        chord_ratio=0,
        percussion_emphasis=0,
        seed=314,
    )
    percussion_profile = harmonic_profile.model_copy(
        update={"percussion_emphasis": 1}
    )

    harmonic_chart = generate_charts(
        "source-weighting",
        mixed,
        harmonic_profile,
    )[0]
    percussion_chart = generate_charts(
        "source-weighting",
        mixed,
        percussion_profile,
    )[0]
    assert harmonic_chart == generate_charts(
        "source-weighting",
        mixed,
        harmonic_profile,
    )[0]
    assert percussion_chart == generate_charts(
        "source-weighting",
        mixed,
        percussion_profile,
    )[0]

    harmonic_selection = {note.time_ms for note in harmonic_chart.notes}
    percussion_selection = {note.time_ms for note in percussion_chart.notes}
    assert len(harmonic_selection & harmonic_times) > len(
        harmonic_selection & percussion_times
    )
    assert len(percussion_selection & percussion_times) > len(
        percussion_selection & harmonic_times
    )
    assert len(harmonic_selection ^ percussion_selection) >= 20
    count_delta = abs(len(harmonic_chart.notes) - len(percussion_chart.notes))
    assert count_delta <= max(1, round(len(harmonic_chart.notes) * 0.08))

    # With one source family absent, the slider normalizes to the evidence
    # that exists rather than hollowing out the chart.
    harmonic_only = mixed.model_copy(
        update={
            "candidates": [
                candidate
                for candidate in mixed_candidates
                if candidate.source == "harmonic"
            ]
        }
    )
    fallback_low = generate_charts(
        "source-fallback",
        harmonic_only,
        harmonic_profile,
    )[0]
    fallback_high = generate_charts(
        "source-fallback",
        harmonic_only,
        percussion_profile,
    )[0]
    assert [
        (note.time_ms, note.lane) for note in fallback_low.notes
    ] == [(note.time_ms, note.lane) for note in fallback_high.notes]


def test_long_notes_and_duplicate_repair_leave_no_lane_collision() -> None:
    analysis = make_analysis()
    chart = generate_charts(
        "project-a",
        analysis,
        ChartProfile(
            difficulty=8,
            chaos=55,
            min_subdivision=16,
            ln_ratio=0.5,
            seed=7,
        ),
    )[0]
    assert any(note.end_time_ms is not None for note in chart.notes)

    first = chart.notes[0]
    duplicate = first.model_copy(update={"id": "forced-duplicate"})
    broken = chart.model_copy(update={"notes": [*chart.notes, duplicate]})
    repaired = validate_and_repair(broken, analysis)

    identities = [(note.time_ms, note.lane) for note in repaired.notes]
    assert len(identities) == len(set(identities))
    assert repaired.quality.hard_errors == []
    assert any("duplicate" in item.lower() for item in repaired.quality.auto_repairs)
    for lane in range(chart.profile.keys):
        lane_notes = sorted(
            (note for note in repaired.notes if note.lane == lane),
            key=lambda note: note.time_ms,
        )
        for prior, current in zip(lane_notes, lane_notes[1:], strict=False):
            assert prior.end_time_ms is None or prior.end_time_ms <= current.time_ms


def test_locking_and_local_regeneration_preserve_locked_and_outside_notes() -> None:
    analysis = make_analysis()
    original = generate_charts(
        "project-a",
        analysis,
        ChartProfile(difficulty=5, min_subdivision=16, seed=31),
    )[0]
    locked = set_locked_range(original, 5_000, 7_000, True)
    locked_snapshot = {
        note.id: note.model_dump(mode="json")
        for note in locked.notes
        if note.locked
    }
    outside_snapshot = {
        note.id: note.model_dump(mode="json")
        for note in locked.notes
        if note.time_ms < 4_000 or note.time_ms >= 9_000
    }

    regenerated = regenerate_chart(
        locked,
        analysis,
        RegenerateRequest(
            start_ms=4_000,
            end_ms=9_000,
            adjustment=Adjustment.HARDER,
            seed=99,
        ),
    )

    by_id = {note.id: note.model_dump(mode="json") for note in regenerated.notes}
    assert all(by_id[note_id] == payload for note_id, payload in locked_snapshot.items())
    assert all(by_id[note_id] == payload for note_id, payload in outside_snapshot.items())
    assert regenerated.revision == locked.revision + 1
    assert regenerated.quality.hard_errors == []

    unlocked = set_locked_range(regenerated, 5_500, 6_500, False)
    assert [(item.start_ms, item.end_ms) for item in unlocked.locked_ranges] == [
        (5_000, 5_500),
        (6_500, 7_000),
    ]


def test_variable_timing_map_round_trips_rational_beats() -> None:
    analysis = make_analysis(
        timing_points=[
            TimingPoint(offset_ms=0, bpm=120),
            TimingPoint(offset_ms=4_000, bpm=150),
        ]
    )
    timing = TimingMap.from_analysis(analysis)
    for time_ms in (0, 1_000, 3_999, 4_000, 8_000, 12_345):
        beat = timing.time_to_beat(time_ms)
        assert abs(timing.beat_to_time(beat) - time_ms) <= 1


def test_non_integral_timing_anchor_restarts_grid_phase() -> None:
    analysis = make_analysis(
        timing_points=[
            TimingPoint(offset_ms=0, bpm=120),
            TimingPoint(offset_ms=4_100, bpm=150),
        ]
    )
    timing = TimingMap.from_analysis(analysis)

    assert timing.time_to_beat(4_100) == Fraction(41, 5)
    nearby = [
        position.time_ms
        for position in timing.grid_positions(3_900, 4_600, 4)
    ]
    assert nearby == [4_000, 4_100, 4_200, 4_300, 4_400, 4_500, 4_600]

    chart = generate_charts(
        "project-a",
        analysis,
        ChartProfile(
            difficulty=10,
            min_subdivision=16,
            seed=17,
        ),
    )[0]
    after_anchor = [
        note.time_ms for note in chart.notes if note.time_ms >= 4_100
    ]
    assert after_anchor
    assert all((time_ms - 4_100) % 100 == 0 for time_ms in after_anchor)


def test_local_difficulty_regeneration_is_strictly_directional() -> None:
    analysis = make_analysis()
    profile = ChartProfile(
        difficulty=5,
        min_subdivision=16,
        chord_ratio=0.2,
        seed=31,
    )
    original = generate_charts("project-a", analysis, profile)[0]
    start_ms, end_ms = 4_000, 9_000

    def local_count(chart: Chart) -> int:
        return sum(
            start_ms <= note.time_ms < end_ms
            for note in chart.notes
        )

    simpler = regenerate_chart(
        original,
        analysis,
        RegenerateRequest(
            start_ms=start_ms,
            end_ms=end_ms,
            adjustment=Adjustment.SIMPLER,
        ),
    )
    harder = regenerate_chart(
        original,
        analysis,
        RegenerateRequest(
            start_ms=start_ms,
            end_ms=end_ms,
            adjustment=Adjustment.HARDER,
        ),
    )
    explicit_same_seed = regenerate_chart(
        original,
        analysis,
        RegenerateRequest(
            start_ms=start_ms,
            end_ms=end_ms,
            adjustment=Adjustment.HARDER,
            seed=profile.seed,
        ),
    )

    assert local_count(simpler) < local_count(original) < local_count(harder)
    assert harder.notes == explicit_same_seed.notes

    alternate_seed = regenerate_chart(
        original,
        analysis,
        RegenerateRequest(
            start_ms=start_ms,
            end_ms=end_ms,
            adjustment=Adjustment.HARDER,
            seed=99,
        ),
    )
    assert local_count(alternate_seed) > local_count(original)


def test_local_regeneration_limits_generation_work_to_selected_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis = make_analysis()
    profile = ChartProfile(
        difficulty=5,
        min_subdivision=16,
        seed=8,
    )
    original = generate_charts("project-a", analysis, profile)[0]
    start_ms, end_ms = 4_000, 9_000
    observed_windows: list[tuple[int, int | None, list[int]]] = []
    real_grid_moments = generator_module._grid_moments

    def recording_grid_moments(
        analysis_value: AnalysisResult,
        profile_value: ChartProfile,
        *,
        start_ms: int = 0,
        end_ms: int | None = None,
    ) -> list[generator_module._Moment]:
        moments = real_grid_moments(
            analysis_value,
            profile_value,
            start_ms=start_ms,
            end_ms=end_ms,
        )
        observed_windows.append(
            (start_ms, end_ms, [moment.time_ms for moment in moments])
        )
        return moments

    monkeypatch.setattr(
        generator_module,
        "_grid_moments",
        recording_grid_moments,
    )
    regenerated = regenerate_chart(
        original,
        analysis,
        RegenerateRequest(
            start_ms=start_ms,
            end_ms=end_ms,
            adjustment=Adjustment.HARDER,
        ),
    )

    assert observed_windows
    assert all(
        observed_start == start_ms and observed_end == end_ms
        for observed_start, observed_end, _ in observed_windows
    )
    assert all(
        start_ms <= time_ms < end_ms
        for _, _, times in observed_windows
        for time_ms in times
    )
    assert regenerated.quality.hard_errors == []


def test_max_nps_is_a_hard_sliding_window_limit_after_chords() -> None:
    analysis = make_analysis()
    base = ChartProfile(
        difficulty=10,
        chaos=80,
        min_subdivision=16,
        chord_ratio=0.8,
        max_chord_size=3,
        seed=44,
    )
    uncapped = generate_charts("project-a", analysis, base)[0]
    capped = generate_charts(
        "project-a",
        analysis,
        base.model_copy(update={"max_nps": 2}),
    )[0]

    assert uncapped.quality.max_chord_size >= 2
    assert uncapped.quality.peak_nps > 2
    assert capped.quality.peak_nps <= 2
    assert not any("exceeds configured maximum" in item for item in capped.quality.warnings)
    times = sorted(note.time_ms for note in capped.notes)
    for endpoint in times:
        assert sum(endpoint - 1_000 < value <= endpoint for value in times) <= 2


def test_section_chaos_uses_only_notes_inside_each_section() -> None:
    analysis = make_analysis()
    notes = [
        ChartNote(
            id=f"regular-{index}",
            lane=0,
            beat=beat_position(index),
            time_ms=index * 500,
        )
        for index in range(4)
    ]
    irregular = [
        (8_000, 0, 16),
        (8_125, 1, 16.25),
        (8_500, 2, 17),
        (9_500, 3, 19),
    ]
    notes.extend(
        ChartNote(
            id=f"irregular-{index}",
            lane=lane,
            beat=beat_position(beat),
            time_ms=time_ms,
        )
        for index, (time_ms, lane, beat) in enumerate(irregular)
    )

    report = build_quality_report(
        notes,
        analysis,
        ChartProfile(min_subdivision=16),
    )
    metrics = {item.section_id: item for item in report.section_metrics}
    assert metrics["intro"].chaos_score == 0
    assert metrics["peak"].chaos_score > metrics["intro"].chaos_score
