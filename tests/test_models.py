from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.models import (
    AnalysisResult,
    BeatPosition,
    ChartNote,
    ChartProfile,
    ChartStyle,
    Section,
)


def test_profile_rejects_o2jam_for_4k() -> None:
    with pytest.raises(ValidationError):
        ChartProfile(keys=4, style=ChartStyle.O2JAM)


def test_profile_rejects_chord_larger_than_key_count() -> None:
    with pytest.raises(ValidationError):
        ChartProfile(keys=4, max_chord_size=5)


def test_long_note_requires_matching_end_fields() -> None:
    with pytest.raises(ValidationError):
        ChartNote(
            id="note-1",
            lane=0,
            beat=BeatPosition(numerator=0, denominator=1),
            time_ms=100,
            end_time_ms=500,
        )


def test_section_requires_positive_duration() -> None:
    with pytest.raises(ValidationError):
        Section(
            id="section-1",
            start_ms=1000,
            end_ms=1000,
            intensity=0.5,
        )


def test_profile_round_trip_is_stable() -> None:
    profile = ChartProfile(
        name="Seven",
        keys=7,
        difficulty=18,
        chaos=72,
        style=ChartStyle.O2JAM,
        secondary_style=ChartStyle.TECH,
        seed=42,
        max_chord_size=4,
        min_subdivision=24,
    )
    restored = ChartProfile.model_validate_json(profile.model_dump_json())
    assert restored == profile


def test_profile_supports_extreme_scale_and_rejects_invalid_secondary() -> None:
    assert ChartProfile(difficulty=20).difficulty == 20
    with pytest.raises(ValidationError):
        ChartProfile(difficulty=21)
    with pytest.raises(ValidationError):
        ChartProfile(
            style=ChartStyle.STREAM,
            secondary_style=ChartStyle.STREAM,
        )
    with pytest.raises(ValidationError):
        ChartProfile(keys=4, secondary_style=ChartStyle.O2JAM)


def test_legacy_profile_gains_backward_compatible_defaults() -> None:
    legacy = ChartProfile.model_validate(
        {
            "name": "Legacy",
            "keys": 4,
            "difficulty": 10,
            "chaos": 35,
            "style": "balanced",
            "ln_ratio": 0.12,
            "seed": 1337,
            "max_nps": None,
            "max_jack": 3,
            "chord_ratio": 0.12,
            "max_chord_size": 2,
            "min_subdivision": 8,
            "hand_balance": 0.5,
            "percussion_emphasis": 0.65,
        }
    )
    assert legacy.secondary_style is None
    assert legacy.auto_subdivision is True


def test_legacy_analysis_gains_timing_assistant_defaults() -> None:
    legacy = AnalysisResult.model_validate(
        {
            "audio_sha256": "a" * 64,
            "sample_rate": 22_050,
            "duration_ms": 1_000,
            "bpm": 120,
            "bpm_candidates": [60, 120, 240],
            "offset_ms": 250,
            "meter": 4,
            "confidence": 0.8,
        }
    )

    assert legacy.meter_denominator == 4
    assert legacy.meter_confidence == 0
    assert legacy.offset_confidence == 0
    assert legacy.meter_candidates == []
    assert legacy.offset_candidates == []
