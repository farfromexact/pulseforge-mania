from __future__ import annotations

import hashlib
import heapq
import json
import math
from bisect import bisect_left, bisect_right, insort
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from typing import Iterable, Sequence

from ..models import (
    Adjustment,
    AnalysisResult,
    Chart,
    ChartNote,
    ChartProfile,
    ChartStyle,
    LockedRange,
    LockRangeRequest,
    RegenerateRequest,
)
from .patterns import PatternPack, PatternTemplate, get_pattern_pack
from .quality import build_quality_report
from .difficulty import (
    active_styles,
    difficulty_progress,
    effective_chord_ratio,
    effective_ln_ratio,
    effective_subdivision,
    expected_chord_size,
    expected_notes_per_moment,
    target_average_nps,
)
from .timing import (
    TimingMap,
    as_fraction,
    beat_position,
    subdivision_slots,
)
from .validation import validate_and_repair


def _stable_digest(*parts: object) -> bytes:
    digest = hashlib.sha256()
    for part in parts:
        if isinstance(part, (dict, list, tuple)):
            encoded = json.dumps(
                part,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ).encode("utf-8")
        else:
            encoded = str(part).encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
    return digest.digest()


def _stable_unit(*parts: object) -> float:
    integer = int.from_bytes(_stable_digest(*parts)[:8], "big")
    return integer / ((1 << 64) - 1)


def _stable_int(limit: int, *parts: object) -> int:
    if limit <= 0:
        return 0
    return int.from_bytes(_stable_digest(*parts)[:8], "big") % limit


def _profile_payload(profile: ChartProfile) -> dict[str, object]:
    return profile.model_dump(mode="json")


@dataclass(frozen=True, slots=True)
class _Moment:
    beat: Fraction
    time_ms: int
    bar: int
    section_id: str | None
    section_label: str
    section_intensity: float
    repeat_group: str | None
    strength: float
    source: str
    score: float


@dataclass(frozen=True, slots=True)
class _AssignedMoment:
    moment: _Moment
    lane: int
    pattern: str


@dataclass(frozen=True, slots=True)
class _BeamState:
    score: float
    assignments: tuple[_AssignedMoment, ...]
    lane_counts: tuple[int, ...]
    last_lane: int | None
    jack_run: int
    previous_pattern: str | None


@dataclass(slots=True)
class _DraftNote:
    moment: _Moment
    lane: int
    source: str
    end_beat: Fraction | None = None
    end_time_ms: int | None = None


_PERCUSSIVE_SOURCES = frozenset(
    {"percussive", "low", "mid", "high", "beat"}
)

_SECTION_DENSITY = {
    "intro": 0.68,
    "calm": 0.78,
    "build": 1.02,
    "peak": 1.28,
    "break": 0.52,
    "outro": 0.72,
}

_PHRASE_PULSE = (0.82, 0.94, 1.04, 1.20)


def _section_for_time(
    analysis: AnalysisResult, time_ms: int
) -> tuple[str | None, str | None, float, str]:
    for section in analysis.sections:
        if section.start_ms <= time_ms < section.end_ms:
            return (
                section.id,
                section.repeat_group,
                section.intensity,
                section.label,
            )
    return None, None, 0.5, "calm"


def _bar_density_weights(
    by_bar: dict[int, list[_Moment]],
) -> dict[int, float]:
    first_bar_by_section: dict[str | None, int] = {}
    for bar, bar_moments in sorted(by_bar.items()):
        section_id = bar_moments[0].section_id
        first_bar_by_section.setdefault(section_id, bar)

    weights: dict[int, float] = {}
    for bar, bar_moments in by_bar.items():
        representative = bar_moments[0]
        local_bar = bar - first_bar_by_section[representative.section_id]
        intensity = sum(moment.strength for moment in bar_moments) / len(
            bar_moments
        )
        section_intensity = representative.section_intensity
        # Section labels establish macro contrast. The four-bar pulse gives
        # phrases a readable arrival point instead of uniform whole-song NPS.
        section_weight = _SECTION_DENSITY.get(
            representative.section_label,
            0.8,
        )
        phrase_weight = _PHRASE_PULSE[local_bar % len(_PHRASE_PULSE)]
        evidence_weight = 0.72 + min(1.0, intensity) * 0.28
        # The score contains section intensity and musical evidence. Keep its
        # contribution deliberately small so a single hot onset cannot starve
        # the rest of a phrase.
        score_weight = 0.92 + min(1.0, section_intensity) * 0.16
        weights[bar] = max(
            0.08,
            section_weight * phrase_weight * evidence_weight * score_weight,
        )
    return weights


def _weighted_bar_targets(
    by_bar: dict[int, list[_Moment]],
    target: int,
) -> dict[int, int]:
    if not by_bar or target <= 0:
        return {bar: 0 for bar in by_bar}
    target = min(target, sum(len(values) for values in by_bar.values()))
    weights = _bar_density_weights(by_bar)
    quotas = {bar: 0 for bar in by_bar}
    queue: list[tuple[float, int]] = []
    for bar, weight in weights.items():
        # Weighted fair queuing: each next note is assigned to the bar whose
        # normalized load is currently smallest. This is deterministic and
        # reaches the exact target without rounding drift.
        heapq.heappush(queue, (1.0 / weight, bar))
    assigned = 0
    while queue and assigned < target:
        _, bar = heapq.heappop(queue)
        if quotas[bar] >= len(by_bar[bar]):
            continue
        quotas[bar] += 1
        assigned += 1
        if quotas[bar] < len(by_bar[bar]):
            heapq.heappush(
                queue,
                ((quotas[bar] + 1) / weights[bar], bar),
            )
    return quotas


def _select_phrase_moments(
    moments: Sequence[_Moment],
    profile: ChartProfile,
    selection_duration_ms: int,
) -> list[_Moment]:
    if not moments:
        return []
    target_objects = round(
        max(0.001, selection_duration_ms / 1_000)
        * target_average_nps(profile)
    )
    target = round(target_objects / expected_notes_per_moment(profile))
    target = max(min(profile.keys, len(moments)), min(len(moments), target))
    by_bar: dict[int, list[_Moment]] = defaultdict(list)
    for moment in moments:
        by_bar[moment.bar].append(moment)
    targets = _weighted_bar_targets(by_bar, target)
    selected: list[_Moment] = []
    for bar, bar_moments in sorted(by_bar.items()):
        quota = targets[bar]
        ranked = sorted(
            bar_moments,
            key=lambda value: (
                -value.score,
                value.time_ms,
                value.beat.numerator,
                value.beat.denominator,
            ),
        )
        selected.extend(ranked[:quota])
    return sorted(selected, key=lambda value: (value.beat, value.time_ms))


def _candidate_evidence(
    analysis: AnalysisResult,
    timing: TimingMap,
    slots_per_beat: int,
    start_ms: int,
    end_ms: int,
    percussion_emphasis: float,
) -> dict[Fraction, tuple[float, str]]:
    buckets: dict[Fraction, dict[str, tuple[float, str]]] = defaultdict(dict)
    for candidate in sorted(
        (
            value
            for value in analysis.candidates
            if start_ms <= value.snapped_time_ms <= end_ms
        ),
        key=lambda value: (
            value.snapped_time_ms,
            value.raw_time_ms,
            value.id,
        ),
    ):
        candidate_beat = timing.time_to_beat(candidate.snapped_time_ms)
        snapped = timing.quantize_beat_at_time(
            candidate_beat,
            candidate.snapped_time_ms,
            slots_per_beat,
        )
        weighted = candidate.strength * 0.68 + candidate.confidence * 0.32
        family = (
            "percussion"
            if candidate.source in _PERCUSSIVE_SOURCES
            else "harmonic"
        )
        previous = buckets[snapped].get(family)
        if previous is None or weighted > previous[0]:
            buckets[snapped][family] = (weighted, candidate.source)

    has_percussion = any("percussion" in value for value in buckets.values())
    has_harmonic = any("harmonic" in value for value in buckets.values())
    if has_percussion and has_harmonic:
        # Keep a small cross-family floor so the non-preferred source remains
        # usable as a smooth fallback at sparse moments.
        percussion_weight = 0.18 + 0.82 * percussion_emphasis
        harmonic_weight = 0.18 + 0.82 * (1.0 - percussion_emphasis)
    else:
        # If analysis produced only one family, normalize to it instead of
        # making the slider accidentally suppress all musical evidence.
        percussion_weight = 1.0 if has_percussion else 0.0
        harmonic_weight = 1.0 if has_harmonic else 0.0

    evidence: dict[Fraction, tuple[float, str]] = {}
    for beat, families in buckets.items():
        options: list[tuple[float, str]] = []
        if "percussion" in families:
            strength, source = families["percussion"]
            options.append((strength * percussion_weight, source))
        if "harmonic" in families:
            strength, source = families["harmonic"]
            options.append((strength * harmonic_weight, source))
        if options:
            evidence[beat] = max(options, key=lambda value: (value[0], value[1]))
    return evidence


def _grid_moments(
    analysis: AnalysisResult,
    profile: ChartProfile,
    *,
    start_ms: int = 0,
    end_ms: int | None = None,
) -> list[_Moment]:
    grid_start_ms = max(0, start_ms)
    grid_end_ms = analysis.duration_ms
    selection_duration_ms = analysis.duration_ms
    if end_ms is not None:
        if end_ms <= grid_start_ms:
            return []
        # Local regeneration owns a half-open interval. Full generation keeps
        # the historical inclusive audio endpoint for byte compatibility.
        grid_end_ms = min(analysis.duration_ms, end_ms - 1)
        selection_duration_ms = max(
            0,
            min(end_ms, analysis.duration_ms) - grid_start_ms,
        )
    if grid_end_ms < grid_start_ms:
        return []

    timing = TimingMap.from_analysis(analysis)
    slots = subdivision_slots(effective_subdivision(profile))
    evidence = _candidate_evidence(
        analysis,
        timing,
        slots,
        grid_start_ms,
        grid_end_ms,
        profile.percussion_emphasis,
    )

    beat_strength = {
        point.index: point.strength + (0.18 if point.downbeat else 0.0)
        for point in analysis.beats
    }
    chaos = profile.chaos / 100
    moments: list[_Moment] = []
    for grid_position in timing.grid_positions(
        grid_start_ms,
        grid_end_ms,
        slots,
    ):
        beat = grid_position.beat
        time_ms = grid_position.time_ms
        phase_slot = grid_position.phase_slot
        if phase_slot == 0:
            predictability = 1.0
        elif slots % 2 == 0 and phase_slot == slots // 2:
            predictability = 0.72
        elif slots % 4 == 0 and phase_slot % (slots // 4) == 0:
            predictability = 0.56
        elif slots % 3 == 0 and phase_slot % (slots // 3) == 0:
            predictability = 0.52
        else:
            predictability = 0.30

        evidence_strength, source = evidence.get(beat, (0.0, "grid"))
        section_id, repeat_group, intensity, section_label = _section_for_time(
            analysis,
            time_ms,
        )
        beat_index = max(0, int(beat))
        detected_beat = beat_strength.get(beat_index, 0.45)
        stable_jitter = _stable_unit(
            analysis.audio_sha256,
            profile.seed,
            "rhythm",
            beat.numerator,
            beat.denominator,
        )
        # Chaos changes which slots survive, but never changes the requested
        # count.  Low chaos favours metric accents; high chaos favours
        # syncopation and stronger seeded variation.
        regularity = predictability * (1.0 - chaos)
        syncopation = (1.0 - predictability) * chaos
        score = (
            evidence_strength * 1.75
            + detected_beat * 0.64
            + intensity * 0.42
            + regularity * 0.72
            + syncopation * 0.68
            + stable_jitter * (0.06 + chaos * 0.48)
        )
        moments.append(
            _Moment(
                beat=beat,
                time_ms=time_ms,
                bar=timing.bar_index(beat),
                section_id=section_id,
                section_label=section_label,
                section_intensity=intensity,
                repeat_group=repeat_group,
                strength=max(evidence_strength, detected_beat),
                source=source,
                score=score,
            )
        )

    if not moments:
        return []

    return _select_phrase_moments(
        moments,
        profile,
        selection_duration_ms,
    )


def _right_hand_share(counts: Sequence[int]) -> float:
    midpoint = len(counts) // 2
    left = float(sum(counts[:midpoint]))
    right = float(sum(counts[-midpoint:])) if midpoint else 0.0
    if len(counts) % 2:
        center = counts[midpoint] / 2
        left += center
        right += center
    return right / (left + right) if left + right else 0.5


def _lane_sequence(
    template: PatternTemplate,
    event_count: int,
    pack: PatternPack,
    profile: ChartProfile,
    *,
    mirror: bool,
    rotation: int,
    sequence_offset: int,
    prior_last_lane: int | None,
    prior_jack_run: int,
    prior_counts: Sequence[int],
) -> tuple[tuple[int, ...], tuple[int, ...], int]:
    counts = list(prior_counts)
    result: list[int] = []
    last_lane = prior_last_lane
    run = prior_jack_run
    for index in range(event_count):
        lane = template.lanes[(index + sequence_offset) % len(template.lanes)]
        lane = (lane + rotation) % pack.keys
        if mirror:
            lane = pack.keys - 1 - lane
        if lane == last_lane:
            run += 1
        else:
            run = 1
        if run > profile.max_jack:
            alternatives = [value for value in range(pack.keys) if value != last_lane]
            lane = min(
                alternatives,
                key=lambda value: (
                    counts[value],
                    _stable_unit(
                        profile.seed,
                        template.name,
                        index,
                        value,
                        "jack-repair",
                    ),
                    value,
                ),
            )
            run = 1
        counts[lane] += 1
        result.append(lane)
        last_lane = lane
    return tuple(result), tuple(counts), run


def _pattern_variants(
    template: PatternTemplate,
    bar: int,
    profile: ChartProfile,
    keys: int,
    motif_key: tuple[str, int] | None = None,
) -> Iterable[tuple[bool, int, int]]:
    stable_key: object = motif_key if motif_key is not None else bar
    rotations = {0}
    if profile.chaos >= 25:
        rotations.add(
            _stable_int(
                keys,
                profile.seed,
                stable_key,
                template.name,
                "rotation",
            )
        )
    if profile.chaos >= 70:
        rotations.add(
            _stable_int(keys, profile.seed, bar, template.name, "rotation-high")
        )
    mirrors = (False, True) if profile.chaos >= 12 else (False,)
    for mirror in mirrors:
        for rotation in sorted(rotations):
            offset = _stable_int(
                len(template.lanes),
                profile.seed,
                stable_key,
                template.name,
                mirror,
                rotation,
                "offset",
            )
            yield mirror, rotation, offset


def _style_penalty(
    template: PatternTemplate,
    profile: ChartProfile,
) -> float:
    styles = active_styles(profile)
    if styles[0] in template.styles:
        penalty = 0.0
    elif len(styles) > 1 and styles[1] in template.styles:
        penalty = 0.52
    else:
        penalty = 2.15

    weights = [(styles[0], 1.0)]
    if len(styles) > 1:
        weights.append((styles[1], 0.42))
    for style, weight in weights:
        if style == ChartStyle.STREAM:
            penalty += (1 - template.streaminess) * 0.88 * weight
        elif style == ChartStyle.CHORDSTREAM:
            penalty += (
                (1 - template.streaminess) * 0.52
                + (1 - template.chordiness) * 0.62
            ) * weight
        elif style == ChartStyle.JACK:
            penalty += (1 - template.jackiness) * 0.92 * weight
        elif style == ChartStyle.CHORDJACK:
            penalty += (
                (1 - template.jackiness) * 0.48
                + (1 - template.chordiness) * 0.68
            ) * weight
        elif style == ChartStyle.LN_FLOW:
            penalty += (1 - template.ln_affinity) * 0.92 * weight
        elif style == ChartStyle.TECH:
            penalty += (1 - template.technicality) * 0.92 * weight
        elif style == ChartStyle.HYBRID:
            identity = (
                template.streaminess
                + template.chordiness
                + template.technicality
            ) / 3
            penalty += abs(identity - 0.58) * 0.55 * weight
    return penalty


def _source_lane_penalty(
    bar_moments: Sequence[_Moment],
    lanes: Sequence[int],
    profile: ChartProfile,
) -> float:
    if profile.keys <= 1:
        return 0.0
    targets = {"low": 0.08, "mid": 0.50, "high": 0.92}
    distances = [
        abs(lane / (profile.keys - 1) - targets[moment.source])
        for moment, lane in zip(bar_moments, lanes, strict=True)
        if moment.source in targets
    ]
    if not distances:
        return 0.0
    strength = 0.34 if profile.keys == 7 else 0.20
    if profile.style == ChartStyle.O2JAM:
        strength += 0.18
    strength *= 1.0 - profile.chaos / 250
    return sum(distances) / len(distances) * strength


def _assign_lanes(
    moments: Sequence[_Moment],
    analysis: AnalysisResult,
    profile: ChartProfile,
) -> list[_AssignedMoment]:
    if not moments:
        return []
    pack = get_pattern_pack(profile.keys)
    by_bar: dict[int, list[_Moment]] = defaultdict(list)
    for moment in moments:
        by_bar[moment.bar].append(moment)
    first_bar_by_section: dict[str | None, int] = {}
    for bar, bar_moments in sorted(by_bar.items()):
        first_bar_by_section.setdefault(bar_moments[0].section_id, bar)

    beam: list[_BeamState] = [
        _BeamState(
            score=0.0,
            assignments=(),
            lane_counts=(0,) * profile.keys,
            last_lane=None,
            jack_run=0,
            previous_pattern=None,
        )
    ]
    target_complexity = 0.16 + difficulty_progress(profile) * 0.82
    target_chaos = profile.chaos / 100
    for bar, bar_moments in sorted(by_bar.items()):
        representative = bar_moments[0]
        local_bar = bar - first_bar_by_section[representative.section_id]
        motif_key = (
            (representative.repeat_group, local_bar % 4)
            if representative.repeat_group
            else None
        )
        preferred_templates = [
            template
            for template in pack.templates
            if any(style in template.styles for style in active_styles(profile))
        ] or list(pack.templates)
        motif_template = None
        if motif_key is not None:
            motif_template = preferred_templates[
                _stable_int(
                    len(preferred_templates),
                    analysis.audio_sha256,
                    profile.style.value,
                    (
                        profile.secondary_style.value
                        if profile.secondary_style is not None
                        else ""
                    ),
                    motif_key,
                    "motif-template",
                )
            ].name
        expanded: list[_BeamState] = []
        for state in beam:
            for template in pack.templates:
                for mirror, rotation, offset in _pattern_variants(
                    template,
                    bar,
                    profile,
                    pack.keys,
                    motif_key,
                ):
                    lanes, counts, jack_run = _lane_sequence(
                        template,
                        len(bar_moments),
                        pack,
                        profile,
                        mirror=mirror,
                        rotation=rotation,
                        sequence_offset=offset,
                        prior_last_lane=state.last_lane,
                        prior_jack_run=state.jack_run,
                        prior_counts=state.lane_counts,
                    )
                    style_penalty = _style_penalty(template, profile)
                    complexity_penalty = abs(
                        template.complexity - target_complexity
                    ) * 1.25
                    chaos_penalty = abs(template.chaos - target_chaos) * 1.65

                    repeated = state.previous_pattern == template.name
                    transition_penalty = (
                        (target_chaos * 0.28)
                        if repeated
                        else ((1 - target_chaos) * 0.24)
                    )
                    balance_penalty = (
                        abs(_right_hand_share(counts) - profile.hand_balance) * 1.4
                    )
                    occupied = sum(count > 0 for count in counts)
                    coverage_penalty = (profile.keys - occupied) / profile.keys * 0.45

                    motif_penalty = (
                        (1 - target_chaos) * 0.82
                        if motif_template is not None
                        and motif_template != template.name
                        else 0.0
                    )
                    source_penalty = _source_lane_penalty(
                        bar_moments,
                        lanes,
                        profile,
                    )

                    jitter = _stable_unit(
                        analysis.audio_sha256,
                        profile.seed,
                        bar,
                        template.name,
                        mirror,
                        rotation,
                    ) * 0.0001
                    score = state.score - (
                        style_penalty
                        + complexity_penalty
                        + chaos_penalty
                        + transition_penalty
                        + balance_penalty
                        + coverage_penalty
                        + motif_penalty
                        + source_penalty
                        + jitter
                    )
                    additions = tuple(
                        _AssignedMoment(moment, lane, template.name)
                        for moment, lane in zip(bar_moments, lanes, strict=True)
                    )
                    expanded.append(
                        _BeamState(
                            score=score,
                            assignments=state.assignments + additions,
                            lane_counts=counts,
                            last_lane=lanes[-1] if lanes else state.last_lane,
                            jack_run=jack_run,
                            previous_pattern=template.name,
                        )
                    )
        beam = sorted(
            expanded,
            key=lambda state: (
                -state.score,
                state.previous_pattern or "",
                state.lane_counts,
                tuple(item.lane for item in state.assignments[-len(bar_moments) :]),
            ),
        )[:8]
    return list(beam[0].assignments) if beam else []


def _add_chords(
    assigned: Sequence[_AssignedMoment],
    profile: ChartProfile,
) -> list[_DraftNote]:
    drafts = [
        _DraftNote(
            moment=item.moment,
            lane=item.lane,
            source=f"generated:{item.pattern}",
        )
        for item in assigned
    ]
    chord_ratio = effective_chord_ratio(profile)
    if not assigned or chord_ratio <= 0 or profile.max_chord_size <= 1:
        return drafts

    pack = get_pattern_pack(profile.keys)
    chord_count = min(
        len(assigned),
        round(len(assigned) * chord_ratio),
    )
    ranked = sorted(
        assigned,
        key=lambda item: (
            -(
                item.moment.strength * 0.74
                + _stable_unit(
                    profile.seed,
                    item.moment.beat.numerator,
                    item.moment.beat.denominator,
                    "chord",
                )
                * 0.26
            ),
            item.moment.time_ms,
        ),
    )[:chord_count]

    average_size = expected_chord_size(profile)
    base_size = max(2, math.floor(average_size))
    fractional_size = average_size - base_size
    for index, item in enumerate(ranked):
        desired_size = base_size
        if (
            fractional_size > 0
            and _stable_unit(
                profile.seed,
                item.moment.time_ms,
                "large-chord",
            )
            < fractional_size
        ):
            desired_size += 1
        desired_size = min(profile.max_chord_size, desired_size)
        occupied = {item.lane}
        for partner in pack.chord_partners[item.lane]:
            if len(occupied) >= desired_size:
                break
            if partner in occupied:
                continue
            occupied.add(partner)
            drafts.append(
                _DraftNote(
                    moment=item.moment,
                    lane=partner,
                    source=f"generated:chord:{index}",
                )
            )
    return drafts


def _add_long_notes(
    drafts: list[_DraftNote],
    analysis: AnalysisResult,
    profile: ChartProfile,
) -> None:
    ln_ratio = effective_ln_ratio(profile)
    if not drafts or ln_ratio <= 0:
        return
    timing = TimingMap.from_analysis(analysis)
    by_lane: dict[int, list[_DraftNote]] = defaultdict(list)
    for draft in drafts:
        by_lane[draft.lane].append(draft)
    for lane_notes in by_lane.values():
        lane_notes.sort(key=lambda value: (value.moment.beat, value.moment.time_ms))

    candidates: list[tuple[float, _DraftNote, Fraction]] = []
    audio_end_beat = timing.time_to_beat(analysis.duration_ms)
    for lane, lane_notes in by_lane.items():
        for index, draft in enumerate(lane_notes):
            next_beat = (
                lane_notes[index + 1].moment.beat
                if index + 1 < len(lane_notes)
                else audio_end_beat
            )
            available = next_beat - draft.moment.beat
            if available < Fraction(1, 4):
                continue
            sustain = 0.0
            if draft.moment.source == "harmonic":
                sustain += 0.45
            sustain += _stable_unit(
                profile.seed,
                lane,
                draft.moment.beat.numerator,
                draft.moment.beat.denominator,
                "ln",
            )
            candidates.append((sustain, draft, available))

    target = min(len(candidates), round(len(drafts) * ln_ratio))
    ranked = sorted(
        candidates,
        key=lambda value: (
            -value[0],
            value[1].moment.time_ms,
            value[1].lane,
        ),
    )[:target]
    durations = (
        (Fraction(1, 2), Fraction(1), Fraction(3, 2), Fraction(2))
        if profile.style.value == "ln_flow"
        else (Fraction(1, 2), Fraction(1), Fraction(3, 2))
    )
    for _, draft, available in ranked:
        chosen = durations[
            _stable_int(
                len(durations),
                profile.seed,
                draft.lane,
                draft.moment.time_ms,
                "ln-duration",
            )
        ]
        duration = min(chosen, available)
        if duration < Fraction(1, 4):
            continue
        end_beat = draft.moment.beat + duration
        end_time_ms = min(analysis.duration_ms, timing.beat_to_time(end_beat))
        if end_time_ms - draft.moment.time_ms < 50:
            continue
        draft.end_beat = end_beat
        draft.end_time_ms = end_time_ms


def _enforce_max_nps(
    drafts: Sequence[_DraftNote],
    profile: ChartProfile,
) -> list[_DraftNote]:
    """Apply the configured peak limit to note starts, including chords."""

    if profile.max_nps is None or not drafts:
        return list(drafts)
    limit = math.floor(profile.max_nps)
    if limit < 1:
        raise ValueError("max_nps must be at least 1 for a non-empty chart")

    by_time: dict[int, list[_DraftNote]] = defaultdict(list)
    for draft in drafts:
        by_time[draft.moment.time_ms].append(draft)

    active_times: deque[int] = deque()
    accepted: list[_DraftNote] = []
    for time_ms, moment_drafts in sorted(by_time.items()):
        while active_times and time_ms - active_times[0] >= 1_000:
            active_times.popleft()
        capacity = max(0, limit - len(active_times))
        ranked = sorted(
            moment_drafts,
            key=lambda draft: (
                draft.source.startswith("generated:chord:"),
                -draft.moment.strength,
                draft.lane,
                draft.source,
                draft.moment.beat.numerator,
                draft.moment.beat.denominator,
            ),
        )
        for draft in ranked[:capacity]:
            accepted.append(draft)
            active_times.append(time_ms)
    return accepted


def _drafts_to_notes(
    drafts: Sequence[_DraftNote],
    chart_key: str,
) -> list[ChartNote]:
    ordered = sorted(
        drafts,
        key=lambda value: (
            value.moment.time_ms,
            value.lane,
            value.end_time_ms or -1,
            value.source,
        ),
    )
    notes: list[ChartNote] = []
    for index, draft in enumerate(ordered):
        note_id = "note-" + _stable_digest(
            chart_key,
            index,
            draft.lane,
            draft.moment.beat.numerator,
            draft.moment.beat.denominator,
            draft.end_time_ms,
        ).hex()[:16]
        notes.append(
            ChartNote(
                id=note_id,
                lane=draft.lane,
                beat=beat_position(draft.moment.beat),
                time_ms=draft.moment.time_ms,
                end_beat=(
                    beat_position(draft.end_beat)
                    if draft.end_beat is not None
                    else None
                ),
                end_time_ms=draft.end_time_ms,
                source=draft.source,
                section_id=draft.moment.section_id,
                locked=False,
            )
        )
    return notes


def _generate_single(
    project_id: str,
    analysis: AnalysisResult,
    profile: ChartProfile,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
) -> Chart:
    windowed = start_ms is not None or end_ms is not None
    range_start_ms = 0 if start_ms is None else start_ms
    profile_payload = _profile_payload(profile)
    chart_hash = _stable_digest(
        analysis.audio_sha256,
        project_id,
        profile_payload,
        "pulseforge-chart-v1",
    ).hex()
    chart_id = f"chart-{chart_hash[:16]}"
    moments = _grid_moments(
        analysis,
        profile,
        start_ms=range_start_ms,
        end_ms=end_ms,
    )
    assigned = _assign_lanes(moments, analysis, profile)
    drafts = _add_chords(assigned, profile)
    _add_long_notes(drafts, analysis, profile)
    drafts = _enforce_max_nps(drafts, profile)
    note_key = chart_hash
    if windowed:
        note_key = _stable_digest(
            chart_hash,
            range_start_ms,
            end_ms,
            "local-window",
        ).hex()
    notes = _drafts_to_notes(drafts, note_key)
    quality = build_quality_report(notes, analysis, profile)
    chart = Chart(
        id=chart_id,
        project_id=project_id,
        profile=profile,
        notes=notes,
        quality=quality,
        created_at=analysis.analyzed_at,
        updated_at=analysis.analyzed_at,
    )
    if windowed:
        # The local chart is an internal candidate set. Cross-boundary
        # constraints and final validation are applied after merging it with
        # immutable outside/locked notes.
        return chart
    return validate_and_repair(chart, analysis)


def generate_charts(
    project_id: str,
    analysis: AnalysisResult,
    profile: ChartProfile,
    variants: int = 1,
) -> list[Chart]:
    if not 1 <= variants <= 3:
        raise ValueError("variants must be between 1 and 3")
    charts: list[Chart] = []
    for variant in range(variants):
        seed = (profile.seed + variant) % 2_147_483_648
        variant_profile = (
            profile if variant == 0 else profile.model_copy(update={"seed": seed})
        )
        charts.append(_generate_single(project_id, analysis, variant_profile))
    return charts


def _adjusted_profile(
    profile: ChartProfile,
    request: RegenerateRequest,
) -> ChartProfile:
    updates: dict[str, object] = {}
    if request.adjustment == Adjustment.SIMPLER:
        updates["difficulty"] = max(1, profile.difficulty - 2)
    elif request.adjustment == Adjustment.HARDER:
        updates["difficulty"] = min(20, profile.difficulty + 2)
    elif request.adjustment == Adjustment.CLEANER:
        updates["chaos"] = max(0, profile.chaos - 25)
    elif request.adjustment == Adjustment.CHAOTIC:
        updates["chaos"] = min(100, profile.chaos + 25)
    elif request.adjustment == Adjustment.MORE_LN:
        updates["ln_ratio"] = min(0.8, profile.ln_ratio + 0.2)
    elif request.adjustment == Adjustment.LESS_LN:
        updates["ln_ratio"] = max(0.0, profile.ln_ratio - 0.2)

    if request.seed is not None:
        updates["seed"] = request.seed
    return profile.model_copy(update=updates)


def _overlaps_range(
    note: ChartNote,
    start_ms: int,
    end_ms: int,
) -> bool:
    note_end = note.end_time_ms if note.end_time_ms is not None else note.time_ms + 1
    return note.time_ms < end_ms and note_end > start_ms


def _overlaps_any_lock(note: ChartNote, ranges: Iterable[LockedRange]) -> bool:
    return note.locked or any(
        _overlaps_range(note, locked.start_ms, locked.end_ms) for locked in ranges
    )


def _merge_safe_replacements(
    replacements: Sequence[ChartNote],
    preserved: Sequence[ChartNote],
    analysis: AnalysisResult,
) -> list[ChartNote]:
    """Keep the requested edit local by treating preserved notes as immutable."""

    timing = TimingMap.from_analysis(analysis)
    preserved_by_lane: dict[int, list[ChartNote]] = defaultdict(list)
    for note in preserved:
        preserved_by_lane[note.lane].append(note)
    for lane_notes in preserved_by_lane.values():
        lane_notes.sort(key=lambda note: (note.time_ms, note.id))

    safe: list[ChartNote] = []
    for replacement in sorted(
        replacements, key=lambda note: (note.time_ms, note.lane, note.id)
    ):
        blocked = False
        shortened_end = replacement.end_time_ms
        for existing in preserved_by_lane.get(replacement.lane, ()):
            if existing.time_ms == replacement.time_ms:
                blocked = True
                break
            existing_end = (
                existing.end_time_ms
                if existing.end_time_ms is not None
                else existing.time_ms + 1
            )
            if existing.time_ms <= replacement.time_ms < existing_end:
                blocked = True
                break
            if (
                shortened_end is not None
                and replacement.time_ms < existing.time_ms < shortened_end
            ):
                shortened_end = existing.time_ms
        if blocked:
            continue
        if shortened_end is not None and shortened_end != replacement.end_time_ms:
            if shortened_end - replacement.time_ms < 50:
                replacement = replacement.model_copy(
                    update={"end_time_ms": None, "end_beat": None}
                )
            else:
                replacement = replacement.model_copy(
                    update={
                        "end_time_ms": shortened_end,
                        "end_beat": beat_position(
                            timing.time_to_beat(shortened_end)
                        ),
                    }
                )
        safe.append(replacement)
    return safe


def _fits_nps_limit(
    time_ms: int,
    accepted_times: Sequence[int],
    limit: int,
) -> bool:
    """Check every one-second window that would contain ``time_ms``."""

    first_future = bisect_left(accepted_times, time_ms)
    after_future_window = bisect_left(accepted_times, time_ms + 1_000)
    endpoints = [time_ms, *accepted_times[first_future:after_future_window]]
    for endpoint in endpoints:
        left = bisect_right(accepted_times, endpoint - 1_000)
        right = bisect_right(accepted_times, endpoint)
        if right - left >= limit:
            return False
    return True


def _filter_replacements_for_nps(
    replacements: Sequence[ChartNote],
    preserved: Sequence[ChartNote],
    profile: ChartProfile,
) -> list[ChartNote]:
    if profile.max_nps is None:
        return list(replacements)
    limit = math.floor(profile.max_nps)
    if limit < 1 and replacements:
        raise ValueError("max_nps must be at least 1 for a non-empty chart")

    accepted_times = sorted(note.time_ms for note in preserved)
    accepted: list[ChartNote] = []
    ordered = sorted(
        replacements,
        key=lambda note: (
            note.time_ms,
            ":chord:" in note.source,
            note.lane,
            note.id,
        ),
    )
    for replacement in ordered:
        if _fits_nps_limit(replacement.time_ms, accepted_times, limit):
            accepted.append(replacement)
            insort(accepted_times, replacement.time_ms)
    return accepted


def _trim_replacements(
    replacements: Sequence[ChartNote],
    target: int,
) -> list[ChartNote]:
    if len(replacements) <= target:
        return list(replacements)
    ranked = sorted(
        replacements,
        key=lambda note: (
            ":chord:" in note.source,
            _stable_digest("local-simpler", note.id),
            note.time_ms,
            note.lane,
        ),
    )
    keep_ids = {note.id for note in ranked[:target]}
    return [note for note in replacements if note.id in keep_ids]


def _augment_harder_replacements(
    replacements: Sequence[ChartNote],
    original_editable: Sequence[ChartNote],
    candidate_pool: Sequence[ChartNote],
    preserved: Sequence[ChartNote],
    analysis: AnalysisResult,
    profile: ChartProfile,
    desired_count: int,
) -> list[ChartNote]:
    if len(replacements) >= desired_count:
        return list(replacements)

    # Falling back to the accepted local notes guarantees that "harder" never
    # reduces load when an alternate seed happens to select a sparse region.
    base = [
        note.model_copy(
            update={
                "source": f"regenerated:harder:retained:{note.source}",
                "locked": False,
            }
        )
        for note in original_editable
    ]
    base = _merge_safe_replacements(base, preserved, analysis)
    base = _filter_replacements_for_nps(base, preserved, profile)
    fixed = [*preserved, *base]
    identities = {(note.time_ms, note.lane) for note in fixed}

    for candidate in sorted(
        candidate_pool,
        key=lambda note: (
            note.time_ms,
            ":chord:" in note.source,
            note.lane,
            note.id,
        ),
    ):
        if len(base) >= desired_count:
            break
        if (candidate.time_ms, candidate.lane) in identities:
            continue
        if (
            sum(note.time_ms == candidate.time_ms for note in fixed)
            >= profile.max_chord_size
        ):
            continue
        safe = _merge_safe_replacements([candidate], fixed, analysis)
        if not safe:
            continue
        nps_safe = _filter_replacements_for_nps(safe, fixed, profile)
        if not nps_safe:
            continue
        accepted = nps_safe[0]
        base.append(accepted)
        fixed.append(accepted)
        identities.add((accepted.time_ms, accepted.lane))
    return base


def regenerate_chart(
    chart: Chart,
    analysis: AnalysisResult,
    request: RegenerateRequest,
) -> Chart:
    temporary_profile = _adjusted_profile(chart.profile, request)
    regenerated = _generate_single(
        chart.project_id,
        analysis,
        temporary_profile,
        start_ms=request.start_ms,
        end_ms=request.end_ms,
    )
    preserved = [
        note
        for note in chart.notes
        if not request.start_ms <= note.time_ms < request.end_ms
        or _overlaps_any_lock(note, chart.locked_ranges)
    ]
    replacements = [
        note.model_copy(
            update={
                "source": f"regenerated:{request.adjustment.value}:{note.source}",
                "locked": False,
            }
        )
        for note in regenerated.notes
        if request.start_ms <= note.time_ms < request.end_ms
        and not _overlaps_any_lock(note, chart.locked_ranges)
    ]
    replacements = _merge_safe_replacements(replacements, preserved, analysis)
    replacements = _filter_replacements_for_nps(
        replacements,
        preserved,
        chart.profile,
    )

    original_editable = [
        note
        for note in chart.notes
        if request.start_ms <= note.time_ms < request.end_ms
        and not _overlaps_any_lock(note, chart.locked_ranges)
    ]
    if request.adjustment == Adjustment.SIMPLER:
        target = len(original_editable)
        if chart.profile.difficulty > 1 and target > 0:
            target -= 1
        replacements = _trim_replacements(replacements, target)
    elif request.adjustment == Adjustment.HARDER:
        desired = len(original_editable)
        if chart.profile.difficulty < 20:
            desired += 1
        if len(replacements) < desired:
            ceiling_profile = temporary_profile.model_copy(
                update={"difficulty": 20}
            )
            ceiling = _generate_single(
                chart.project_id,
                analysis,
                ceiling_profile,
                start_ms=request.start_ms,
                end_ms=request.end_ms,
            )
            ceiling_candidates = [
                note.model_copy(
                    update={
                        "source": (
                            f"regenerated:{request.adjustment.value}:"
                            f"{note.source}"
                        ),
                        "locked": False,
                    }
                )
                for note in ceiling.notes
                if request.start_ms <= note.time_ms < request.end_ms
                and not _overlaps_any_lock(note, chart.locked_ranges)
            ]
            replacements = _augment_harder_replacements(
                replacements,
                original_editable,
                [*replacements, *ceiling_candidates],
                preserved,
                analysis,
                chart.profile,
                desired,
            )
    merged_notes = sorted(
        preserved + replacements,
        key=lambda note: (note.time_ms, note.lane, note.id),
    )
    quality = build_quality_report(merged_notes, analysis, chart.profile)
    result = chart.model_copy(
        update={
            "notes": merged_notes,
            "quality": quality,
            "revision": chart.revision + 1,
            "updated_at": analysis.analyzed_at
            + timedelta(microseconds=chart.revision + 1),
        }
    )
    return validate_and_repair(result, analysis)


def _range_id(chart_id: str, start_ms: int, end_ms: int) -> str:
    return "lock-" + _stable_digest(chart_id, start_ms, end_ms, "lock").hex()[:12]


def _normalized_ranges(
    chart_id: str,
    intervals: Iterable[tuple[int, int]],
) -> list[LockedRange]:
    ordered = sorted(intervals)
    if not ordered:
        return []
    merged: list[tuple[int, int]] = []
    for start_ms, end_ms in ordered:
        if start_ms < 0 or end_ms <= start_ms:
            raise ValueError("locked ranges require 0 <= start_ms < end_ms")
        if merged and start_ms <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end_ms))
        else:
            merged.append((start_ms, end_ms))
    return [
        LockedRange(
            id=_range_id(chart_id, start_ms, end_ms),
            start_ms=start_ms,
            end_ms=end_ms,
        )
        for start_ms, end_ms in merged
    ]


def set_locked_range(
    chart: Chart,
    start_ms: int,
    end_ms: int,
    locked: bool,
) -> Chart:
    if start_ms < 0 or end_ms <= start_ms:
        raise ValueError("locked ranges require 0 <= start_ms < end_ms")
    intervals = [
        (value.start_ms, value.end_ms) for value in chart.locked_ranges
    ]
    if locked:
        intervals.append((start_ms, end_ms))
    else:
        subtracted: list[tuple[int, int]] = []
        for current_start, current_end in intervals:
            if current_end <= start_ms or current_start >= end_ms:
                subtracted.append((current_start, current_end))
                continue
            if current_start < start_ms:
                subtracted.append((current_start, start_ms))
            if current_end > end_ms:
                subtracted.append((end_ms, current_end))
        intervals = subtracted
    ranges = _normalized_ranges(chart.id, intervals)
    notes = [
        note.model_copy(
            update={
                "locked": any(
                    _overlaps_range(note, value.start_ms, value.end_ms)
                    for value in ranges
                )
            }
        )
        for note in chart.notes
    ]
    return chart.model_copy(
        update={
            "notes": notes,
            "locked_ranges": ranges,
            "revision": chart.revision + 1,
            "updated_at": chart.updated_at + timedelta(microseconds=1),
        }
    )


def lock_chart_range(chart: Chart, request: LockRangeRequest) -> Chart:
    return set_locked_range(
        chart,
        request.start_ms,
        request.end_ms,
        request.locked,
    )
