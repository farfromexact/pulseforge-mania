export type AnalysisStatus = "pending" | "running" | "complete" | "error";
export type JobStatus =
  | "queued"
  | "running"
  | "complete"
  | "error"
  | "interrupted";

export type ChartStyle =
  | "readable"
  | "balanced"
  | "stream"
  | "jack"
  | "chordjack"
  | "ln_flow"
  | "o2jam";

export type RegenerateAdjustment =
  | "simpler"
  | "harder"
  | "cleaner"
  | "chaotic"
  | "more_ln"
  | "less_ln";

export interface HealthResponse {
  status: "ok";
  app: string;
  version: string;
}

export interface TimingPoint {
  offset_ms: number;
  bpm: number;
  meter: number;
  confidence: number;
  source: "detected" | "manual";
}

export interface BeatPoint {
  index: number;
  time_ms: number;
  strength: number;
  downbeat: boolean;
}

export type SectionLabel =
  | "intro"
  | "calm"
  | "build"
  | "peak"
  | "break"
  | "outro";

export interface Section {
  id: string;
  start_ms: number;
  end_ms: number;
  label: SectionLabel;
  intensity: number;
  repeat_group: string | null;
}

export interface CandidateNote {
  id: string;
  raw_time_ms: number;
  snapped_time_ms: number;
  beat: number;
  bar: number;
  subdivision: number;
  strength: number;
  confidence: number;
  source: "percussive" | "harmonic" | "low" | "mid" | "high" | "beat";
  sustain_ms: number;
  section_id: string | null;
}

export interface AnalysisResult {
  schema_version: string;
  analyzer_version: string;
  audio_sha256: string;
  sample_rate: number;
  duration_ms: number;
  bpm: number;
  bpm_candidates: number[];
  offset_ms: number;
  meter: number;
  confidence: number;
  needs_confirmation: boolean;
  beats: BeatPoint[];
  timing_points: TimingPoint[];
  sections: Section[];
  candidates: CandidateNote[];
  waveform_peaks: number[];
  warnings: string[];
  analyzed_at: string;
}

export interface ProjectManifest {
  schema_version: string;
  generator_version: string;
  id: string;
  title: string;
  artist: string;
  creator: string;
  original_filename: string;
  audio_filename: string;
  audio_sha256: string;
  duration_ms: number;
  analysis_status: AnalysisStatus;
  analysis_error: string | null;
  timing_confirmed: boolean;
  chart_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface ChartProfile {
  name: string;
  keys: 4 | 7;
  difficulty: number;
  chaos: number;
  style: ChartStyle;
  ln_ratio: number;
  seed: number;
  max_nps: number | null;
  max_jack: number;
  chord_ratio: number;
  max_chord_size: number;
  min_subdivision: 4 | 8 | 12 | 16;
  hand_balance: number;
  percussion_emphasis: number;
}

export interface BeatPosition {
  numerator: number;
  denominator: number;
}

export interface ChartNote {
  id: string;
  lane: number;
  beat: BeatPosition;
  time_ms: number;
  end_beat: BeatPosition | null;
  end_time_ms: number | null;
  source: string;
  section_id: string | null;
  locked: boolean;
}

export interface LockedRange {
  id: string;
  start_ms: number;
  end_ms: number;
}

export interface SectionMetric {
  section_id: string;
  note_count: number;
  average_nps: number;
  peak_nps: number;
  difficulty_score: number;
  chaos_score: number;
}

export interface QualityReport {
  note_count: number;
  ln_count: number;
  average_nps: number;
  peak_nps: number;
  chord_ratio: number;
  max_chord_size: number;
  max_jack: number;
  lane_distribution: number[];
  hand_balance: number;
  lane_entropy: number;
  rhythm_entropy: number;
  difficulty_score: number;
  chaos_score: number;
  quantization_error_p95_ms: number;
  hard_errors: string[];
  warnings: string[];
  auto_repairs: string[];
  section_metrics: SectionMetric[];
  star_rating: number | null;
  calculator_version: string | null;
}

export interface Chart {
  schema_version: string;
  generator_version: string;
  id: string;
  project_id: string;
  profile: ChartProfile;
  notes: ChartNote[];
  locked_ranges: LockedRange[];
  quality: QualityReport;
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface ProjectDetail {
  manifest: ProjectManifest;
  analysis: AnalysisResult | null;
  charts: Chart[];
}

export interface JobRecord {
  id: string;
  project_id: string;
  kind: "analysis";
  status: JobStatus;
  progress: number;
  message: string;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface TimingUpdate {
  bpm: number;
  offset_ms: number;
  meter: number;
  timing_points: TimingPoint[];
  confirmed: boolean;
}

export interface GenerateChartsRequest {
  profile: ChartProfile;
  variants: number;
}

export interface GenerateChartsResponse {
  charts: Chart[];
}

export interface RegenerateRequest {
  start_ms: number;
  end_ms: number;
  adjustment: RegenerateAdjustment;
  seed?: number;
}

export interface LockRangeRequest {
  start_ms: number;
  end_ms: number;
  locked: boolean;
}

export interface SelectionRange {
  startMs: number;
  endMs: number;
}

export type WorkspaceTab = "timing" | "chart";

export const DEFAULT_PROFILE: ChartProfile = {
  name: "Balanced",
  keys: 4,
  difficulty: 5,
  chaos: 35,
  style: "balanced",
  ln_ratio: 0.12,
  seed: 1337,
  max_nps: null,
  max_jack: 3,
  chord_ratio: 0.12,
  max_chord_size: 2,
  min_subdivision: 8,
  hand_balance: 0.5,
  percussion_emphasis: 0.65,
};

export const STYLE_LABELS: Record<ChartStyle, { label: string; detail: string }> = {
  readable: { label: "清晰", detail: "规律、易读、少突变" },
  balanced: { label: "均衡", detail: "密度和手感自然推进" },
  stream: { label: "Stream", detail: "连续交互与楼梯流" },
  jack: { label: "Jack", detail: "同轨重复与锚点" },
  chordjack: { label: "Chordjack", detail: "和弦重复与爆发" },
  ln_flow: { label: "LN Flow", detail: "长条交织与释放" },
  o2jam: { label: "O2Jam", detail: "7K 音高感与传统编排" },
};

export const SECTION_LABELS: Record<SectionLabel, string> = {
  intro: "前奏",
  calm: "平稳",
  build: "推进",
  peak: "高潮",
  break: "间奏",
  outro: "尾奏",
};
