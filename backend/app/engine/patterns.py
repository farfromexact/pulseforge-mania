from __future__ import annotations

from dataclasses import dataclass

from ..models import ChartStyle


@dataclass(frozen=True, slots=True)
class PatternTemplate:
    name: str
    lanes: tuple[int, ...]
    styles: frozenset[ChartStyle]
    complexity: float
    chaos: float
    jackiness: float = 0.0
    chordiness: float = 0.0
    ln_affinity: float = 0.0


@dataclass(frozen=True, slots=True)
class PatternPack:
    keys: int
    templates: tuple[PatternTemplate, ...]
    chord_partners: tuple[tuple[int, ...], ...]


# These are deliberately authored independently.  In particular, the 7K pack
# uses a center lane, split-hand sweeps, and O2Jam-style outer/center anchors;
# it is not a scaled copy of the 4K lane sequences.
PACK_4K = PatternPack(
    keys=4,
    templates=(
        PatternTemplate(
            "4k-readable",
            (0, 2, 1, 3, 1, 2, 0, 3),
            frozenset({ChartStyle.READABLE, ChartStyle.BALANCED}),
            0.20,
            0.12,
        ),
        PatternTemplate(
            "4k-balanced",
            (0, 2, 1, 3, 2, 0, 3, 1),
            frozenset({ChartStyle.BALANCED, ChartStyle.READABLE}),
            0.38,
            0.28,
        ),
        PatternTemplate(
            "4k-stream-stair",
            (0, 1, 2, 3, 2, 1, 0, 1, 2, 3),
            frozenset({ChartStyle.STREAM, ChartStyle.BALANCED}),
            0.55,
            0.38,
        ),
        PatternTemplate(
            "4k-stream-cross",
            (0, 2, 1, 3, 0, 2, 3, 1),
            frozenset({ChartStyle.STREAM}),
            0.64,
            0.56,
        ),
        PatternTemplate(
            "4k-minijack",
            (0, 0, 2, 1, 1, 3, 2, 2, 0, 3, 3, 1),
            frozenset({ChartStyle.JACK}),
            0.69,
            0.64,
            jackiness=0.85,
        ),
        PatternTemplate(
            "4k-chordjack-anchor",
            (0, 2, 0, 2, 1, 3, 1, 3),
            frozenset({ChartStyle.CHORDJACK}),
            0.78,
            0.58,
            jackiness=0.48,
            chordiness=1.0,
        ),
        PatternTemplate(
            "4k-ln-weave",
            (0, 2, 3, 1, 2, 0, 1, 3),
            frozenset({ChartStyle.LN_FLOW, ChartStyle.BALANCED}),
            0.52,
            0.48,
            ln_affinity=1.0,
        ),
    ),
    chord_partners=(
        (2, 1, 3),
        (3, 2, 0),
        (0, 1, 3),
        (1, 2, 0),
    ),
)


PACK_7K = PatternPack(
    keys=7,
    templates=(
        PatternTemplate(
            "7k-readable-center",
            (0, 3, 6, 2, 4, 1, 5, 3),
            frozenset({ChartStyle.READABLE, ChartStyle.BALANCED}),
            0.20,
            0.10,
        ),
        PatternTemplate(
            "7k-balanced-split",
            (0, 4, 1, 5, 2, 6, 3, 2, 4, 1, 5, 3),
            frozenset({ChartStyle.BALANCED, ChartStyle.READABLE}),
            0.38,
            0.27,
        ),
        PatternTemplate(
            "7k-stream-wave",
            (0, 1, 2, 3, 4, 5, 6, 5, 4, 3, 2, 1),
            frozenset({ChartStyle.STREAM}),
            0.58,
            0.36,
        ),
        PatternTemplate(
            "7k-stream-split",
            (0, 4, 1, 5, 2, 6, 3, 0, 5, 1, 6, 2, 4, 3),
            frozenset({ChartStyle.STREAM, ChartStyle.BALANCED}),
            0.67,
            0.59,
        ),
        PatternTemplate(
            "7k-minijack-columns",
            (0, 0, 4, 1, 1, 5, 2, 2, 6, 3, 3, 4),
            frozenset({ChartStyle.JACK}),
            0.72,
            0.62,
            jackiness=0.88,
        ),
        PatternTemplate(
            "7k-chordjack-split",
            (0, 4, 0, 4, 1, 5, 1, 5, 2, 6, 3, 6),
            frozenset({ChartStyle.CHORDJACK}),
            0.80,
            0.57,
            jackiness=0.52,
            chordiness=1.0,
        ),
        PatternTemplate(
            "7k-ln-orbit",
            (3, 0, 4, 1, 5, 2, 6, 3, 2, 4, 1, 5),
            frozenset({ChartStyle.LN_FLOW, ChartStyle.BALANCED}),
            0.57,
            0.49,
            ln_affinity=1.0,
        ),
        PatternTemplate(
            "7k-o2jam-anchor",
            (0, 3, 6, 1, 4, 2, 5, 3, 0, 4, 6, 2, 3, 5),
            frozenset({ChartStyle.O2JAM}),
            0.66,
            0.51,
            chordiness=0.44,
            ln_affinity=0.35,
        ),
        PatternTemplate(
            "7k-o2jam-roll",
            (0, 1, 3, 5, 6, 4, 2, 3, 1, 0, 4, 6, 2, 5),
            frozenset({ChartStyle.O2JAM, ChartStyle.STREAM}),
            0.76,
            0.68,
            chordiness=0.28,
        ),
    ),
    chord_partners=(
        (3, 4, 6, 2, 5, 1),
        (4, 5, 3, 6, 2, 0),
        (5, 4, 6, 3, 1, 0),
        (0, 6, 1, 5, 2, 4),
        (1, 2, 0, 3, 5, 6),
        (2, 1, 3, 0, 4, 6),
        (3, 2, 0, 4, 1, 5),
    ),
)


def get_pattern_pack(keys: int) -> PatternPack:
    if keys == 4:
        return PACK_4K
    if keys == 7:
        return PACK_7K
    raise ValueError("only 4K and 7K pattern packs are supported")
