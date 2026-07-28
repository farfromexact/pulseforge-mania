from __future__ import annotations

from collections.abc import Sequence

from ..models import ChartProfile, ChartStyle


_NPS_ANCHORS: dict[int, tuple[tuple[int, float], ...]] = {
    # Calibrated against a small, mixed Ranked corpus. These are object NPS
    # targets (every key in a chord counts) rather than universal star ratings.
    4: (
        (1, 1.6),
        (5, 3.8),
        (10, 7.5),
        (15, 12.2),
        (20, 17.0),
    ),
    7: (
        (1, 2.0),
        (5, 5.5),
        (10, 12.0),
        (15, 22.0),
        (20, 34.0),
    ),
}


_LOAD_MULTIPLIERS: dict[int, dict[ChartStyle, float]] = {
    4: {
        ChartStyle.READABLE: 0.72,
        ChartStyle.BALANCED: 1.00,
        ChartStyle.STREAM: 0.86,
        ChartStyle.CHORDSTREAM: 1.04,
        ChartStyle.JACK: 0.90,
        ChartStyle.CHORDJACK: 1.10,
        ChartStyle.LN_FLOW: 0.88,
        ChartStyle.TECH: 0.92,
        ChartStyle.HYBRID: 1.00,
        ChartStyle.O2JAM: 1.00,
    },
    7: {
        ChartStyle.READABLE: 0.68,
        ChartStyle.BALANCED: 0.92,
        ChartStyle.STREAM: 0.72,
        ChartStyle.CHORDSTREAM: 1.04,
        ChartStyle.JACK: 0.82,
        ChartStyle.CHORDJACK: 1.10,
        ChartStyle.LN_FLOW: 0.90,
        ChartStyle.TECH: 0.90,
        ChartStyle.HYBRID: 1.00,
        ChartStyle.O2JAM: 0.96,
    },
}


_CHORD_FLOORS: dict[int, dict[ChartStyle, tuple[float, float]]] = {
    4: {
        ChartStyle.READABLE: (0.05, 0.12),
        ChartStyle.BALANCED: (0.10, 0.32),
        ChartStyle.STREAM: (0.04, 0.12),
        ChartStyle.CHORDSTREAM: (0.25, 0.70),
        ChartStyle.JACK: (0.06, 0.20),
        ChartStyle.CHORDJACK: (0.35, 0.80),
        ChartStyle.LN_FLOW: (0.08, 0.24),
        ChartStyle.TECH: (0.10, 0.30),
        ChartStyle.HYBRID: (0.14, 0.42),
        ChartStyle.O2JAM: (0.14, 0.42),
    },
    7: {
        ChartStyle.READABLE: (0.10, 0.30),
        ChartStyle.BALANCED: (0.18, 0.63),
        ChartStyle.STREAM: (0.08, 0.28),
        ChartStyle.CHORDSTREAM: (0.35, 0.85),
        ChartStyle.JACK: (0.15, 0.45),
        ChartStyle.CHORDJACK: (0.40, 0.85),
        ChartStyle.LN_FLOW: (0.20, 0.55),
        ChartStyle.TECH: (0.18, 0.53),
        ChartStyle.HYBRID: (0.22, 0.67),
        ChartStyle.O2JAM: (0.25, 0.70),
    },
}


_LN_FLOORS: dict[ChartStyle, tuple[float, float]] = {
    ChartStyle.READABLE: (0.02, 0.08),
    ChartStyle.BALANCED: (0.04, 0.16),
    ChartStyle.STREAM: (0.00, 0.05),
    ChartStyle.CHORDSTREAM: (0.00, 0.06),
    ChartStyle.JACK: (0.00, 0.04),
    ChartStyle.CHORDJACK: (0.00, 0.03),
    ChartStyle.LN_FLOW: (0.25, 0.72),
    ChartStyle.TECH: (0.04, 0.20),
    ChartStyle.HYBRID: (0.08, 0.28),
    ChartStyle.O2JAM: (0.10, 0.34),
}


def difficulty_progress(profile: ChartProfile) -> float:
    return (profile.difficulty - 1) / 19


def active_styles(profile: ChartProfile) -> tuple[ChartStyle, ...]:
    if (
        profile.secondary_style is None
        or profile.secondary_style == profile.style
    ):
        return (profile.style,)
    return profile.style, profile.secondary_style


def _interpolate(
    anchors: Sequence[tuple[int, float]],
    level: float,
) -> float:
    if level <= anchors[0][0]:
        return anchors[0][1]
    for (left_level, left_value), (right_level, right_value) in zip(
        anchors,
        anchors[1:],
        strict=False,
    ):
        if level <= right_level:
            position = (level - left_level) / (right_level - left_level)
            return left_value + (right_value - left_value) * position
    return anchors[-1][1]


def _style_load_multiplier(profile: ChartProfile) -> float:
    table = _LOAD_MULTIPLIERS[profile.keys]
    primary = table[profile.style]
    if profile.secondary_style is None:
        return primary
    secondary = table[profile.secondary_style]
    return primary * 0.75 + secondary * 0.25


def target_average_nps(profile: ChartProfile) -> float:
    target = _interpolate(_NPS_ANCHORS[profile.keys], profile.difficulty)
    target *= _style_load_multiplier(profile)
    if profile.max_nps is not None:
        # A peak cap needs headroom for phrase accents; otherwise a chart can
        # sit on the cap almost continuously and lose all musical contrast.
        target = min(target, profile.max_nps * 0.82)
    return max(0.25, target)


def target_peak_nps(profile: ChartProfile) -> float:
    if profile.max_nps is not None:
        return profile.max_nps
    progress = difficulty_progress(profile)
    return target_average_nps(profile) * (1.55 + progress * 0.30)


def effective_subdivision(profile: ChartProfile) -> int:
    if not profile.auto_subdivision:
        return profile.min_subdivision
    thresholds = (
        (
            (1, 8),
            (4, 12),
            (8, 16),
            (14, 24),
            (18, 32),
        )
        if profile.keys == 4
        else (
            (1, 8),
            (3, 12),
            (7, 16),
            (12, 24),
            (17, 32),
        )
    )
    automatic = thresholds[0][1]
    for minimum_level, denominator in thresholds:
        if profile.difficulty >= minimum_level:
            automatic = denominator
    return max(profile.min_subdivision, automatic)


def _floor_for_style(
    table: dict[ChartStyle, tuple[float, float]],
    style: ChartStyle,
    progress: float,
) -> float:
    start, end = table[style]
    return start + (end - start) * progress


def effective_chord_ratio(profile: ChartProfile) -> float:
    if profile.chord_ratio <= 0 or profile.max_chord_size <= 1:
        return 0.0
    progress = difficulty_progress(profile)
    table = _CHORD_FLOORS[profile.keys]
    floor = _floor_for_style(table, profile.style, progress)
    if profile.secondary_style is not None:
        secondary = _floor_for_style(
            table,
            profile.secondary_style,
            progress,
        )
        floor = max(floor, secondary * 0.55)
    return min(0.88, max(profile.chord_ratio, floor))


def effective_ln_ratio(profile: ChartProfile) -> float:
    if profile.ln_ratio <= 0:
        return 0.0
    progress = difficulty_progress(profile)
    floor = _floor_for_style(_LN_FLOORS, profile.style, progress)
    if profile.secondary_style is not None:
        secondary = _floor_for_style(
            _LN_FLOORS,
            profile.secondary_style,
            progress,
        )
        floor = max(floor, secondary * 0.55)
    return min(0.80, max(profile.ln_ratio, floor))


def expected_chord_size(profile: ChartProfile) -> float:
    if profile.max_chord_size <= 1:
        return 1.0
    progress = difficulty_progress(profile)
    size = 2.0
    if profile.max_chord_size >= 3:
        size += max(0.0, (progress - 0.25) / 0.75) * 0.72
    if profile.max_chord_size >= 4:
        size += max(0.0, (progress - 0.62) / 0.38) * 0.52
    if profile.max_chord_size >= 5 and profile.keys == 7:
        size += max(0.0, (progress - 0.82) / 0.18) * 0.34
    return min(float(profile.max_chord_size), size)


def expected_notes_per_moment(profile: ChartProfile) -> float:
    ratio = effective_chord_ratio(profile)
    return 1.0 + ratio * (expected_chord_size(profile) - 1.0)


def skill_signature(profile: ChartProfile) -> str:
    values = active_styles(profile)
    return " + ".join(value.value for value in values)


def estimated_load_level(
    keys: int,
    average_nps: float,
    peak_nps: float,
    *,
    chord_ratio: float = 0.0,
    ln_ratio: float = 0.0,
    max_jack: int = 1,
) -> float:
    anchors = _NPS_ANCHORS[keys]

    def inverse(value: float) -> float:
        if value <= anchors[0][1]:
            return max(1.0, value / max(anchors[0][1], 0.001))
        for (left_level, left_value), (right_level, right_value) in zip(
            anchors,
            anchors[1:],
            strict=False,
        ):
            if value <= right_value:
                position = (value - left_value) / (right_value - left_value)
                return left_level + (right_level - left_level) * position
        overflow = (value - anchors[-1][1]) / max(anchors[-1][1], 0.001)
        return min(20.0, anchors[-1][0] + overflow * 3.0)

    sustained_level = inverse(average_nps)
    peak_level = inverse(peak_nps / 1.72)
    pattern_bonus = (
        min(1.2, chord_ratio * 1.2)
        + min(0.6, ln_ratio * 0.8)
        + min(1.0, max(0, max_jack - 2) * 0.09)
    )
    return min(
        20.0,
        max(0.0, sustained_level * 0.76 + peak_level * 0.24 + pattern_bonus),
    )
