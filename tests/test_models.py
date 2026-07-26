from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.models import (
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
        difficulty=8,
        chaos=72,
        style=ChartStyle.O2JAM,
        seed=42,
        max_chord_size=4,
    )
    restored = ChartProfile.model_validate_json(profile.model_dump_json())
    assert restored == profile
