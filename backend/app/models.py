from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class JsonModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class AnalysisStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    ERROR = "error"


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETE = "complete"
    ERROR = "error"
    INTERRUPTED = "interrupted"


class ChartStyle(str, Enum):
    READABLE = "readable"
    BALANCED = "balanced"
    STREAM = "stream"
    CHORDSTREAM = "chordstream"
    JACK = "jack"
    CHORDJACK = "chordjack"
    LN_FLOW = "ln_flow"
    TECH = "tech"
    HYBRID = "hybrid"
    O2JAM = "o2jam"


class Adjustment(str, Enum):
    SIMPLER = "simpler"
    HARDER = "harder"
    CLEANER = "cleaner"
    CHAOTIC = "chaotic"
    MORE_LN = "more_ln"
    LESS_LN = "less_ln"


class TimingPoint(JsonModel):
    offset_ms: int = Field(ge=-60_000)
    bpm: float = Field(gt=1, le=1000)
    meter: int = Field(default=4, ge=1, le=32)
    meter_denominator: Literal[4, 8] = 4
    confidence: float = Field(default=1.0, ge=0, le=1)
    source: Literal["detected", "manual"] = "detected"


class MeterCandidate(JsonModel):
    numerator: int = Field(ge=1, le=32)
    denominator: Literal[4, 8] = 4
    grouping: list[int] = Field(default_factory=list, min_length=1)
    phase: int = Field(default=0, ge=0)
    confidence: float = Field(ge=0, le=1)
    suggested_offset_ms: int = Field(ge=-60_000)
    reason: str = Field(default="", max_length=160)

    @model_validator(mode="after")
    def validate_grouping(self) -> "MeterCandidate":
        if any(group <= 0 for group in self.grouping):
            raise ValueError("meter grouping values must be positive")
        if sum(self.grouping) != self.numerator:
            raise ValueError("meter grouping must sum to the numerator")
        if self.phase >= self.numerator:
            raise ValueError("meter phase must be smaller than the numerator")
        return self


class OffsetCandidate(JsonModel):
    offset_ms: int = Field(ge=-60_000)
    delta_ms: int
    confidence: float = Field(ge=0, le=1)
    estimated_error_ms: float = Field(ge=0, le=250)
    source: Literal["onset_alignment", "beat_tracker"] = "onset_alignment"


class BeatPoint(JsonModel):
    index: int = Field(ge=0)
    time_ms: int
    strength: float = Field(default=0.5, ge=0, le=1)
    downbeat: bool = False


class Section(JsonModel):
    id: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    label: Literal["intro", "calm", "build", "peak", "break", "outro"] = "calm"
    intensity: float = Field(ge=0, le=1)
    repeat_group: str | None = None

    @model_validator(mode="after")
    def validate_range(self) -> "Section":
        if self.end_ms <= self.start_ms:
            raise ValueError("section end_ms must be greater than start_ms")
        return self


class CandidateNote(JsonModel):
    id: str
    raw_time_ms: int = Field(ge=0)
    snapped_time_ms: int = Field(ge=0)
    beat: float = Field(ge=0)
    bar: int = Field(ge=0)
    subdivision: int = Field(default=4, ge=1, le=64)
    strength: float = Field(ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    source: Literal[
        "percussive",
        "harmonic",
        "low",
        "mid",
        "high",
        "beat",
    ] = "percussive"
    sustain_ms: int = Field(default=0, ge=0)
    section_id: str | None = None


class AnalysisResult(JsonModel):
    schema_version: str = "1.0"
    analyzer_version: str = "legacy"
    audio_sha256: str
    sample_rate: int = Field(gt=0)
    duration_ms: int = Field(gt=0)
    bpm: float = Field(gt=1, le=1000)
    bpm_candidates: list[float] = Field(min_length=3, max_length=3)
    offset_ms: int
    meter: int = Field(default=4, ge=1, le=32)
    meter_denominator: Literal[4, 8] = 4
    confidence: float = Field(ge=0, le=1)
    meter_confidence: float = Field(default=0.0, ge=0, le=1)
    offset_confidence: float = Field(default=0.0, ge=0, le=1)
    meter_candidates: list[MeterCandidate] = Field(default_factory=list)
    offset_candidates: list[OffsetCandidate] = Field(default_factory=list)
    needs_confirmation: bool = False
    beats: list[BeatPoint] = Field(default_factory=list)
    timing_points: list[TimingPoint] = Field(default_factory=list)
    sections: list[Section] = Field(default_factory=list)
    candidates: list[CandidateNote] = Field(default_factory=list)
    waveform_peaks: list[float] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    analyzed_at: datetime = Field(default_factory=utc_now)


class ProjectManifest(JsonModel):
    schema_version: str = "1.0"
    generator_version: str = "0.2.0"
    id: str
    title: str = Field(min_length=1, max_length=200)
    artist: str = Field(default="Unknown Artist", max_length=200)
    creator: str = Field(default="PulseForge", max_length=100)
    original_filename: str
    audio_filename: str
    audio_sha256: str
    duration_ms: int = Field(default=0, ge=0)
    analysis_status: AnalysisStatus = AnalysisStatus.PENDING
    analysis_error: str | None = None
    timing_confirmed: bool = False
    chart_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class TimingUpdate(JsonModel):
    bpm: float = Field(gt=1, le=1000)
    offset_ms: int = Field(ge=-60_000)
    meter: int = Field(default=4, ge=1, le=32)
    meter_denominator: Literal[4, 8] = 4
    timing_points: list[TimingPoint] = Field(default_factory=list)
    confirmed: bool = True


class ChartProfile(JsonModel):
    name: str = Field(default="Balanced", min_length=1, max_length=80)
    keys: Literal[4, 7] = 4
    difficulty: int = Field(default=7, ge=1, le=20)
    chaos: int = Field(default=35, ge=0, le=100)
    style: ChartStyle = ChartStyle.BALANCED
    secondary_style: ChartStyle | None = None
    ln_ratio: float = Field(default=0.12, ge=0, le=0.8)
    seed: int = Field(default=1337, ge=0, le=2_147_483_647)
    max_nps: float | None = Field(default=None, gt=0, le=100)
    max_jack: int = Field(default=6, ge=1, le=32)
    chord_ratio: float = Field(default=0.18, ge=0, le=0.8)
    max_chord_size: int = Field(default=3, ge=1, le=7)
    min_subdivision: Literal[4, 8, 12, 16, 24, 32] = 8
    auto_subdivision: bool = True
    hand_balance: float = Field(default=0.5, ge=0, le=1)
    percussion_emphasis: float = Field(default=0.65, ge=0, le=1)

    @model_validator(mode="after")
    def validate_for_keys(self) -> "ChartProfile":
        if self.max_chord_size > self.keys:
            raise ValueError("max_chord_size cannot exceed key count")
        if self.style == ChartStyle.O2JAM and self.keys != 7:
            raise ValueError("O2Jam style is only available for 7K")
        if self.secondary_style == ChartStyle.O2JAM and self.keys != 7:
            raise ValueError("O2Jam secondary style is only available for 7K")
        if self.secondary_style == self.style:
            raise ValueError("secondary_style must differ from style")
        return self


class BeatPosition(JsonModel):
    numerator: int = Field(ge=0)
    denominator: int = Field(default=1, gt=0, le=192)

    @property
    def value(self) -> float:
        return self.numerator / self.denominator


class ChartNote(JsonModel):
    id: str
    lane: int = Field(ge=0)
    beat: BeatPosition
    time_ms: int = Field(ge=0)
    end_beat: BeatPosition | None = None
    end_time_ms: int | None = Field(default=None, ge=0)
    source: str = "generated"
    section_id: str | None = None
    locked: bool = False

    @model_validator(mode="after")
    def validate_hold(self) -> "ChartNote":
        if (self.end_beat is None) != (self.end_time_ms is None):
            raise ValueError("end_beat and end_time_ms must both be present for long notes")
        if self.end_time_ms is not None and self.end_time_ms <= self.time_ms:
            raise ValueError("long note must end after it starts")
        return self


class LockedRange(JsonModel):
    id: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_range(self) -> "LockedRange":
        if self.end_ms <= self.start_ms:
            raise ValueError("locked range end_ms must be greater than start_ms")
        return self


class SectionMetric(JsonModel):
    section_id: str
    note_count: int = Field(ge=0)
    average_nps: float = Field(ge=0)
    peak_nps: float = Field(ge=0)
    difficulty_score: float = Field(ge=0)
    chaos_score: float = Field(ge=0)


class QualityReport(JsonModel):
    note_count: int = Field(ge=0)
    ln_count: int = Field(ge=0)
    average_nps: float = Field(ge=0)
    peak_nps: float = Field(ge=0)
    sustained_nps: float = Field(default=0, ge=0)
    target_average_nps: float = Field(default=0, ge=0)
    target_peak_nps: float = Field(default=0, ge=0)
    chord_ratio: float = Field(ge=0, le=1)
    chord_note_ratio: float = Field(default=0, ge=0, le=1)
    max_chord_size: int = Field(ge=0)
    max_jack: int = Field(ge=0)
    fast_overlap_ratio: float = Field(default=0, ge=0, le=1)
    lane_distribution: list[int] = Field(default_factory=list)
    hand_balance: float = Field(default=0.5, ge=0, le=1)
    lane_entropy: float = Field(ge=0)
    rhythm_entropy: float = Field(ge=0)
    difficulty_score: float = Field(ge=0)
    chaos_score: float = Field(ge=0)
    skill_signature: str = "balanced"
    quantization_error_p95_ms: float = Field(ge=0)
    hard_errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    auto_repairs: list[str] = Field(default_factory=list)
    section_metrics: list[SectionMetric] = Field(default_factory=list)
    star_rating: float | None = Field(default=None, ge=0)
    calculator_version: str | None = None


class Chart(JsonModel):
    schema_version: str = "1.0"
    generator_version: str = "0.2.0"
    id: str
    project_id: str
    profile: ChartProfile
    notes: list[ChartNote]
    locked_ranges: list[LockedRange] = Field(default_factory=list)
    quality: QualityReport
    revision: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class GenerateChartsRequest(JsonModel):
    profile: ChartProfile
    variants: int = Field(default=1, ge=1, le=3)


class GenerateChartsResponse(JsonModel):
    charts: list[Chart]


class RegenerateRequest(JsonModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    adjustment: Adjustment
    seed: int | None = Field(default=None, ge=0, le=2_147_483_647)

    @model_validator(mode="after")
    def validate_range(self) -> "RegenerateRequest":
        if self.end_ms <= self.start_ms:
            raise ValueError("end_ms must be greater than start_ms")
        return self


class LockRangeRequest(JsonModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    locked: bool = True

    @model_validator(mode="after")
    def validate_range(self) -> "LockRangeRequest":
        if self.end_ms <= self.start_ms:
            raise ValueError("end_ms must be greater than start_ms")
        return self


class JobRecord(JsonModel):
    id: str
    project_id: str
    kind: Literal["analysis"]
    status: JobStatus = JobStatus.QUEUED
    progress: int = Field(default=0, ge=0, le=100)
    message: str = ""
    error: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class ProjectDetail(JsonModel):
    manifest: ProjectManifest
    analysis: AnalysisResult | None = None
    charts: list[Chart] = Field(default_factory=list)


class HealthResponse(JsonModel):
    status: Literal["ok"] = "ok"
    app: str
    version: str


class ErrorResponse(JsonModel):
    detail: str
