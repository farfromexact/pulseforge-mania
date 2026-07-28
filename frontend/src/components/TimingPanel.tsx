import {
  AlertCircle,
  AudioLines,
  Check,
  CheckCircle2,
  Gauge,
  LoaderCircle,
  MousePointerClick,
  Plus,
  RefreshCw,
  Sparkles,
  TimerReset,
  Trash2,
  TriangleAlert,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type {
  AnalysisResult,
  BeatPoint,
  JobRecord,
  MeterCandidate,
  OffsetCandidate,
  ProjectManifest,
  SelectionRange,
  TimingPoint,
  TimingUpdate,
} from "../types";
import { SECTION_LABELS } from "../types";
import { formatDuration, formatTime, normalizeBpm } from "../utils";
import {
  WaveformTimeline,
  type WaveformTimelineHandle,
} from "./WaveformTimeline";

const METER_OPTIONS = [
  { numerator: 2, denominator: 4 as const, label: "2/4" },
  { numerator: 3, denominator: 4 as const, label: "3/4" },
  { numerator: 4, denominator: 4 as const, label: "4/4" },
  { numerator: 5, denominator: 4 as const, label: "5/4" },
  { numerator: 6, denominator: 4 as const, label: "6/4" },
  { numerator: 7, denominator: 4 as const, label: "7/4" },
  { numerator: 8, denominator: 4 as const, label: "8/4" },
  { numerator: 6, denominator: 8 as const, label: "6/8" },
  { numerator: 7, denominator: 8 as const, label: "7/8" },
  { numerator: 8, denominator: 8 as const, label: "8/8" },
];

function meterSignature(numerator: number, denominator: number): string {
  return `${numerator}/${denominator}`;
}

function buildPreviewBeats(
  points: TimingPoint[],
  durationMs: number,
): BeatPoint[] {
  const sorted = [...points].sort((left, right) => left.offset_ms - right.offset_ms);
  const beats: BeatPoint[] = [];
  sorted.forEach((point, pointIndex) => {
    const intervalMs = 60_000 / point.bpm;
    if (!Number.isFinite(intervalMs) || intervalMs <= 0) return;
    const segmentStart = pointIndex === 0 ? 0 : point.offset_ms;
    const segmentEnd = Math.min(
      durationMs,
      sorted[pointIndex + 1]?.offset_ms ?? durationMs,
    );
    const firstBeat = Math.ceil((segmentStart - point.offset_ms) / intervalMs - 1e-7);
    const lastBeat = Math.floor((segmentEnd - point.offset_ms) / intervalMs - 1e-7);
    for (let beat = firstBeat; beat <= lastBeat && beats.length < 20_000; beat += 1) {
      const timeMs = Math.round(point.offset_ms + beat * intervalMs);
      if (timeMs < 0 || timeMs > durationMs) continue;
      const position = ((beat % point.meter) + point.meter) % point.meter;
      beats.push({
        index: beats.length,
        time_ms: timeMs,
        strength: 0.5,
        downbeat: position === 0,
      });
    }
  });
  const unique = new Map<number, BeatPoint>();
  beats
    .sort((left, right) => left.time_ms - right.time_ms)
    .forEach((beat) => {
      const existing = unique.get(beat.time_ms);
      if (!existing || beat.downbeat) unique.set(beat.time_ms, beat);
    });
  return [...unique.values()].map((beat, index) => ({ ...beat, index }));
}

interface TimingPanelProps {
  manifest: ProjectManifest;
  analysis: AnalysisResult | null;
  audioUrl: string;
  job: JobRecord | null;
  busy: boolean;
  selection: SelectionRange | null;
  onSelectionChange: (selection: SelectionRange) => void;
  onAnalyze: () => Promise<void>;
  onConfirm: (update: TimingUpdate) => Promise<void>;
}

function confidenceLabel(confidence: number): string {
  if (confidence >= 0.85) return "高置信";
  if (confidence >= 0.65) return "建议试听";
  return "需要校准";
}

export function TimingPanel({
  manifest,
  analysis,
  audioUrl,
  job,
  busy,
  selection,
  onSelectionChange,
  onAnalyze,
  onConfirm,
}: TimingPanelProps) {
  const [bpm, setBpm] = useState(analysis?.bpm ?? 120);
  const [offsetMs, setOffsetMs] = useState(analysis?.offset_ms ?? 0);
  const [meter, setMeter] = useState(analysis?.meter ?? 4);
  const [meterDenominator, setMeterDenominator] = useState<4 | 8>(
    analysis?.meter_denominator ?? 4,
  );
  const [tapBpm, setTapBpm] = useState<number | null>(null);
  const [tapCount, setTapCount] = useState(0);
  const [currentMs, setCurrentMs] = useState(0);
  const [downbeatTapCount, setDownbeatTapCount] = useState(0);
  const [downbeatTapSnapped, setDownbeatTapSnapped] = useState(false);
  const [timingPoints, setTimingPoints] = useState<TimingPoint[]>(
    analysis?.timing_points ?? [],
  );
  const tapTimesRef = useRef<number[]>([]);
  const downbeatTapBaseRef = useRef<number | null>(null);
  const downbeatDeltasRef = useRef<number[]>([]);
  const waveformRef = useRef<WaveformTimelineHandle>(null);

  useEffect(() => {
    if (!analysis) return;
    setBpm(analysis.bpm);
    setOffsetMs(analysis.offset_ms);
    setMeter(analysis.meter);
    setMeterDenominator(analysis.meter_denominator ?? 4);
    setTimingPoints(analysis.timing_points);
    setTapBpm(null);
    setTapCount(0);
    setDownbeatTapCount(0);
    setDownbeatTapSnapped(false);
    tapTimesRef.current = [];
    downbeatTapBaseRef.current = null;
    downbeatDeltasRef.current = [];
  }, [analysis]);

  const candidateBpms = useMemo(() => {
    if (!analysis) return [];
    return [...new Set([analysis.bpm, ...analysis.bpm_candidates])]
      .filter((value) => Number.isFinite(value))
      .slice(0, 4);
  }, [analysis]);

  const meterCandidates = useMemo<MeterCandidate[]>(() => {
    if (!analysis) return [];
    if ((analysis.meter_candidates ?? []).length > 0) {
      return analysis.meter_candidates;
    }
    return [
      {
        numerator: analysis.meter,
        denominator: analysis.meter_denominator ?? 4,
        grouping:
          analysis.meter === 6 && analysis.meter_denominator === 8
            ? [3, 3]
            : [analysis.meter],
        phase: 0,
        confidence: analysis.meter_confidence || Math.min(0.55, analysis.confidence),
        suggested_offset_ms: analysis.offset_ms,
        reason: "旧分析缓存：请试听重音确认",
      },
    ];
  }, [analysis]);

  const offsetCandidates = useMemo<OffsetCandidate[]>(() => {
    if (!analysis) return [];
    if ((analysis.offset_candidates ?? []).length > 0) {
      return analysis.offset_candidates;
    }
    return [
      {
        offset_ms: analysis.offset_ms,
        delta_ms: 0,
        confidence:
          analysis.offset_confidence || Math.min(0.6, analysis.confidence),
        estimated_error_ms: 24,
        source: "beat_tracker",
      },
    ];
  }, [analysis]);

  const activeOffsetCandidates = useMemo<OffsetCandidate[]>(() => {
    const primaryMeter = meterCandidates[0];
    const selectedMeter = meterCandidates.find(
      (candidate) =>
        candidate.numerator === meter &&
        candidate.denominator === meterDenominator,
    );
    if (!primaryMeter || !selectedMeter) return offsetCandidates;
    const phaseDelta =
      selectedMeter.suggested_offset_ms - primaryMeter.suggested_offset_ms;
    return offsetCandidates.map((candidate) => ({
      ...candidate,
      offset_ms: candidate.offset_ms + phaseDelta,
    }));
  }, [meter, meterCandidates, meterDenominator, offsetCandidates]);

  const previewTimingPoints = useMemo<TimingPoint[]>(() => {
    if (!analysis) return [];
    const points =
      timingPoints.length > 0
        ? timingPoints.map((point, index) =>
            index === 0
              ? {
                  ...point,
                  bpm,
                  offset_ms: offsetMs,
                  meter,
                  meter_denominator: meterDenominator,
                }
              : point,
          )
        : [
            {
              bpm,
              offset_ms: offsetMs,
              meter,
              meter_denominator: meterDenominator,
              confidence: 1,
              source: "manual" as const,
            },
          ];
    return points.sort((left, right) => left.offset_ms - right.offset_ms);
  }, [analysis, bpm, meter, meterDenominator, offsetMs, timingPoints]);

  const previewBeats = useMemo(
    () => buildPreviewBeats(previewTimingPoints, analysis?.duration_ms ?? 0),
    [analysis?.duration_ms, previewTimingPoints],
  );

  const registerTap = () => {
    const now = performance.now();
    const previous = tapTimesRef.current.at(-1);
    if (previous != null && now - previous > 2_000) {
      tapTimesRef.current = [];
    }
    tapTimesRef.current.push(now);
    tapTimesRef.current = tapTimesRef.current.slice(-9);
    setTapCount(tapTimesRef.current.length);

    if (tapTimesRef.current.length >= 2) {
      const intervals = tapTimesRef.current
        .slice(1)
        .map((time, index) => time - tapTimesRef.current[index]);
      const trimmed =
        intervals.length >= 5
          ? [...intervals].sort((a, b) => a - b).slice(1, -1)
          : intervals;
      const average =
        trimmed.reduce((total, value) => total + value, 0) / trimmed.length;
      const next = normalizeBpm(60_000 / average);
      setTapBpm(next);
      setBpm(next);
    }
  };

  const resetDownbeatTap = () => {
    downbeatTapBaseRef.current = null;
    downbeatDeltasRef.current = [];
    setDownbeatTapCount(0);
    setDownbeatTapSnapped(false);
  };

  const registerDownbeatTap = () => {
    if (!analysis || !Number.isFinite(bpm) || bpm <= 1) return;
    const barDurationMs = (60_000 / bpm) * meter;
    if (!Number.isFinite(barDurationMs) || barDurationMs <= 0) return;

    const nearestBeat = analysis.beats.reduce<BeatPoint | null>((nearest, beat) => {
      if (!nearest) return beat;
      return Math.abs(beat.time_ms - currentMs) <
        Math.abs(nearest.time_ms - currentMs)
        ? beat
        : nearest;
    }, null);
    const snapped =
      nearestBeat != null && Math.abs(nearestBeat.time_ms - currentMs) <= 180;
    const observedMs = snapped ? nearestBeat.time_ms : currentMs;
    const baseOffset = downbeatTapBaseRef.current ?? offsetMs;
    if (downbeatTapBaseRef.current == null) {
      downbeatTapBaseRef.current = baseOffset;
    }
    const barIndex = Math.round((observedMs - baseOffset) / barDurationMs);
    const delta = observedMs - (baseOffset + barIndex * barDurationMs);
    downbeatDeltasRef.current = [...downbeatDeltasRef.current, delta].slice(-8);
    const ordered = [...downbeatDeltasRef.current].sort((left, right) => left - right);
    const stable =
      ordered.length >= 5 ? ordered.slice(1, -1) : ordered;
    const average =
      stable.reduce((total, value) => total + value, 0) / stable.length;
    setOffsetMs(Math.round(baseOffset + average));
    setDownbeatTapCount(downbeatDeltasRef.current.length);
    setDownbeatTapSnapped(snapped);
  };

  const startGridAudition = (
    targetOffset = offsetMs,
    targetMeter = meter,
  ) => {
    if (!analysis || !Number.isFinite(bpm) || bpm <= 1) return;
    const barDurationMs = (60_000 / bpm) * targetMeter;
    let startMs = targetOffset;
    if (startMs < 0) {
      startMs += Math.ceil(-startMs / barDurationMs) * barDurationMs;
    }
    if (startMs >= analysis.duration_ms) {
      startMs = Math.max(0, analysis.duration_ms - barDurationMs * 2);
    }
    const endMs = Math.min(
      analysis.duration_ms,
      startMs + barDurationMs * 2,
    );
    const auditionRange = {
      startMs: Math.max(0, Math.round(startMs)),
      endMs: Math.max(0, Math.round(endMs)),
    };
    onSelectionChange(auditionRange);
    window.requestAnimationFrame(() => {
      waveformRef.current?.audition(
        auditionRange.startMs,
        auditionRange.endMs,
        { loop: true, metronome: true },
      );
    });
  };

  const chooseMeterCandidate = (candidate: MeterCandidate) => {
    setMeter(candidate.numerator);
    setMeterDenominator(candidate.denominator);
    setOffsetMs(candidate.suggested_offset_ms);
    resetDownbeatTap();
    startGridAudition(candidate.suggested_offset_ms, candidate.numerator);
  };

  const chooseOffsetCandidate = (candidate: OffsetCandidate) => {
    setOffsetMs(candidate.offset_ms);
    resetDownbeatTap();
    startGridAudition(candidate.offset_ms, meter);
  };

  if (!analysis) {
    const failed = manifest.analysis_status === "error";
    const processing =
      manifest.analysis_status === "running" ||
      job?.status === "queued" ||
      job?.status === "running";

    return (
      <div className="workspace-stack">
        <section className="analysis-hero panel">
          <div className="analysis-orbit" aria-hidden="true">
            <span />
            <span />
            <span />
            <Sparkles size={27} />
          </div>
          <span className="eyebrow">FAST LOCAL ANALYSIS</span>
          <h2>{failed ? "分析没有完成" : "先读取这首歌的节拍骨架"}</h2>
          <p>
            提取 BPM、offset、重拍、段落强度和候选起音。分析缓存一次，
            之后更换难度或 seed 无需重新读取音乐。
          </p>
          <dl className="analysis-facts">
            <div>
              <dt>音频</dt>
              <dd>{manifest.original_filename}</dd>
            </div>
            <div>
              <dt>时长</dt>
              <dd>{formatDuration(manifest.duration_ms)}</dd>
            </div>
            <div>
              <dt>状态</dt>
              <dd>{processing ? "分析中" : failed ? "需要重试" : "等待分析"}</dd>
            </div>
          </dl>

          {failed && (
            <div className="inline-alert error">
              <AlertCircle size={17} />
              {manifest.analysis_error ?? "分析器返回了错误，请重试。"}
            </div>
          )}

          {processing && job ? (
            <div className="job-progress">
              <div className="job-progress-head">
                <span>
                  <LoaderCircle className="spin" size={16} />
                  {job.message || "正在分析音频"}
                </span>
                <b>{job.progress}%</b>
              </div>
              <div className="progress-track">
                <span style={{ width: `${job.progress}%` }} />
              </div>
            </div>
          ) : (
            <button
              type="button"
              className="button primary hero-action"
              onClick={() => void onAnalyze()}
              disabled={busy}
            >
              {busy ? (
                <LoaderCircle className="spin" size={18} />
              ) : (
                <Sparkles size={18} />
              )}
              {failed ? "重新分析" : "开始快速分析"}
            </button>
          )}
        </section>

        <section className="unranked-callout panel">
          <TriangleAlert size={18} />
          <div>
            <strong>个人练习 / Unranked</strong>
            <p>生成工具不用于 Ranked 谱面的 timing 或 hit objects。</p>
          </div>
        </section>
      </div>
    );
  }

  const meterConfidence =
    analysis.meter_confidence || meterCandidates[0]?.confidence || 0;
  const offsetConfidence =
    analysis.offset_confidence || activeOffsetCandidates[0]?.confidence || 0;
  const combinedConfidence =
    (analysis.confidence + meterConfidence + offsetConfidence) / 3;
  const confidence = Math.round(combinedConfidence * 100);
  const displayedTimingPoints = previewTimingPoints;
  const hasAutomaticTimingAssist =
    (analysis.meter_candidates ?? []).length >= 3 &&
    (analysis.offset_candidates ?? []).length >= 2;

  const submitTiming = async () => {
    const submittedPoints =
      (timingPoints.length > 0
        ? timingPoints.map((point, index) =>
            index === 0
              ? {
                  ...point,
                  bpm,
                  offset_ms: offsetMs,
                  meter,
                  meter_denominator: meterDenominator,
                  confidence: 1,
                  source: "manual" as const,
                }
              : point,
          )
        : [
            {
              bpm,
              offset_ms: offsetMs,
              meter,
              meter_denominator: meterDenominator,
              confidence: 1,
              source: "manual" as const,
            },
          ])
        .sort((left, right) => left.offset_ms - right.offset_ms)
        .map((point) => ({
          ...point,
          confidence: 1,
          source: "manual" as const,
        }));
    await onConfirm({
      bpm,
      offset_ms: offsetMs,
      meter,
      meter_denominator: meterDenominator,
      timing_points: submittedPoints,
      confirmed: true,
    });
  };

  const updateAnchor = (
    index: number,
    field: "offset_ms" | "bpm" | "meter",
    value: number,
  ) => {
    setTimingPoints((points) =>
      points.map((point, pointIndex) =>
        pointIndex === index
          ? {
              ...point,
              [field]: value,
              confidence: 1,
              source: "manual",
            }
          : point,
      ),
    );
  };

  const updateAnchorMeter = (
    index: number,
    nextMeter: number,
    nextDenominator: 4 | 8,
  ) => {
    setTimingPoints((points) =>
      points.map((point, pointIndex) =>
        pointIndex === index
          ? {
              ...point,
              meter: nextMeter,
              meter_denominator: nextDenominator,
              confidence: 1,
              source: "manual",
            }
          : point,
      ),
    );
  };

  const addTimingAnchor = () => {
    const currentPoints =
      timingPoints.length > 0
        ? timingPoints
        : [
            {
              bpm,
              offset_ms: offsetMs,
              meter,
              meter_denominator: meterDenominator,
              confidence: 1,
              source: "manual" as const,
            },
          ];
    const lastOffset = Math.max(...currentPoints.map((point) => point.offset_ms));
    const selectionOffset = selection?.startMs;
    const proposedOffset =
      selectionOffset != null && selectionOffset > offsetMs
        ? selectionOffset
        : lastOffset + Math.max(1, Math.round((60_000 / bpm) * meter));
    const uniqueOffset = currentPoints.some(
      (point) => point.offset_ms === proposedOffset,
    )
      ? proposedOffset + 1
      : proposedOffset;
    setTimingPoints([
      ...currentPoints,
      {
        bpm,
        offset_ms: uniqueOffset,
        meter,
        meter_denominator: meterDenominator,
        confidence: 1,
        source: "manual" as const,
      },
    ].sort((left, right) => left.offset_ms - right.offset_ms));
  };

  return (
    <div className="workspace-stack">
      <section className="timing-summary panel">
        <div className="timing-summary-main">
          <span className="eyebrow">TIMING WORKBENCH</span>
          <h2>先把拍子对齐，再让规则开始工作</h2>
          <p>
            系统先判断速度、拍号和首拍位置；你只需要听两小节，选更贴音乐的方案。
          </p>
          <div className="timing-confidence-strip">
            <span>
              BPM <b>{Math.round(analysis.confidence * 100)}%</b>
            </span>
            <span>
              拍号 <b>{Math.round(meterConfidence * 100)}%</b>
            </span>
            <span>
              Offset <b>{Math.round(offsetConfidence * 100)}%</b>
            </span>
          </div>
        </div>
        <div
          className={`confidence-dial ${
            combinedConfidence < 0.65 ? "is-low" : ""
          }`}
          style={{ "--confidence": `${confidence * 3.6}deg` } as React.CSSProperties}
        >
          <div>
            <b>{confidence}%</b>
            <span>{confidenceLabel(combinedConfidence)}</span>
          </div>
        </div>
      </section>

      {(analysis.needs_confirmation || analysis.warnings.length > 0) && (
        <section className="warning-stack">
          {(analysis.warnings.length
            ? analysis.warnings
            : ["分析置信度不足，请至少试听开头和高潮段。"]
          ).map((warning) => (
            <div className="inline-alert warning" key={warning}>
              <TriangleAlert size={16} />
              {warning}
            </div>
          ))}
        </section>
      )}

      <WaveformTimeline
        ref={waveformRef}
        audioUrl={audioUrl}
        durationMs={analysis.duration_ms}
        waveformPeaks={analysis.waveform_peaks}
        beats={previewBeats}
        selection={selection}
        onSelectionChange={onSelectionChange}
        onTimeChange={setCurrentMs}
      />

      {analysis.sections.length > 0 && (
        <section className="section-strip panel">
          <header>
            <div>
              <span className="eyebrow">SONG STRUCTURE</span>
              <strong>选择段落试听</strong>
            </div>
            <span>{analysis.sections.length} 个段落</span>
          </header>
          <div className="section-buttons">
            {analysis.sections.map((section) => (
              <button
                type="button"
                key={section.id}
                className={
                  selection?.startMs === section.start_ms &&
                  selection.endMs === section.end_ms
                    ? "is-selected"
                    : ""
                }
                onClick={() =>
                  onSelectionChange({
                    startMs: section.start_ms,
                    endMs: section.end_ms,
                  })
                }
              >
                <i style={{ opacity: 0.28 + section.intensity * 0.72 }} />
                <span>{SECTION_LABELS[section.label]}</span>
                <small>{formatTime(section.start_ms)}</small>
              </button>
            ))}
          </div>
        </section>
      )}

      <section className="timing-controls panel">
        <header className="section-heading">
          <div>
            <span className="eyebrow">GRID SETTINGS</span>
            <h3>拍网格</h3>
          </div>
          {manifest.timing_confirmed && (
            <span className="status-pill success">
              <CheckCircle2 size={14} />
              已确认
            </span>
          )}
        </header>

        <div className="bpm-candidates">
          {candidateBpms.map((candidate, index) => (
            <button
              type="button"
              key={`${candidate}-${index}`}
              className={
                Math.abs(candidate - bpm) < 0.01 ? "is-selected" : ""
              }
              onClick={() => setBpm(candidate)}
            >
              <small>{index === 0 ? "检测值" : `候选 ${index}`}</small>
              <strong>{candidate.toFixed(candidate % 1 === 0 ? 0 : 2)}</strong>
              <span>BPM</span>
              {Math.abs(candidate - bpm) < 0.01 && <Check size={14} />}
            </button>
          ))}
        </div>

        <section className="meter-assistant">
          <header>
            <div>
              <span className="eyebrow">AUTO METER</span>
              <strong>拍号不用猜，听重音选方案</strong>
              <small>
                自动候选按重音循环排序；节拍器会在每小节第一拍发出更高、更响的声音。
              </small>
            </div>
            <div className="meter-assistant-actions">
              {!hasAutomaticTimingAssist && (
                <button
                  type="button"
                  className="button secondary"
                  onClick={() => void onAnalyze()}
                  disabled={busy}
                >
                  {busy ? (
                    <LoaderCircle className="spin" size={15} />
                  ) : (
                    <Sparkles size={15} />
                  )}
                  重新分析候选
                </button>
              )}
              <button
                type="button"
                className="button secondary"
                onClick={() => startGridAudition()}
              >
                <AudioLines size={15} />
                试听当前两小节
              </button>
            </div>
          </header>
          <div className="meter-candidate-grid">
            {meterCandidates.slice(0, 3).map((candidate, index) => {
              const selected =
                candidate.numerator === meter &&
                candidate.denominator === meterDenominator;
              return (
                <button
                  type="button"
                  className={`meter-candidate ${selected ? "is-selected" : ""}`}
                  key={`${candidate.numerator}/${candidate.denominator}-${candidate.phase}`}
                  onClick={() => chooseMeterCandidate(candidate)}
                >
                  <span>
                    {index === 0 ? "自动推荐" : `候选 ${index + 1}`}
                    <b>{Math.round(candidate.confidence * 100)}%</b>
                  </span>
                  <strong>
                    {meterSignature(
                      candidate.numerator,
                      candidate.denominator,
                    )}
                  </strong>
                  <small>{candidate.reason}</small>
                  <i>
                    <em
                      style={{
                        width: `${Math.max(4, candidate.confidence * 100)}%`,
                      }}
                    />
                  </i>
                  {selected && <Check size={14} />}
                </button>
              );
            })}
          </div>
          <div className="downbeat-tap">
            <button type="button" onPointerDown={registerDownbeatTap}>
              <MousePointerClick size={17} />
              TAP 小节第一拍
            </button>
            <div>
              <strong>
                {downbeatTapCount > 0
                  ? `已采样 ${downbeatTapCount} 次 · ${offsetMs}ms`
                  : "音乐播放时，只在每小节第一拍点按"}
              </strong>
              <span>
                {downbeatTapCount > 0
                  ? downbeatTapSnapped
                    ? "已吸附到附近真实起音，降低手速误差"
                    : "附近没有明显起音，本次保留人工 Tap"
                  : "它判断小节相位；最后的毫秒精度由自动 Offset 候选完成"}
              </span>
            </div>
            <button
              type="button"
              className="tap-reset"
              aria-label="清除小节首拍 Tap"
              onClick={resetDownbeatTap}
            >
              <RefreshCw size={14} />
            </button>
          </div>
        </section>

        <div className="timing-form-grid">
          <label className="field">
            <span>BPM</span>
            <div className="input-with-unit">
              <input
                type="number"
                min={1}
                max={1000}
                step={0.01}
                value={bpm}
                onChange={(event) => setBpm(Number(event.target.value))}
              />
              <em>BPM</em>
            </div>
          </label>

          <label className="field">
            <span>拍号</span>
            <select
              value={meterSignature(meter, meterDenominator)}
              onChange={(event) => {
                const option = METER_OPTIONS.find(
                  (candidate) => candidate.label === event.target.value,
                );
                if (!option) return;
                setMeter(option.numerator);
                setMeterDenominator(option.denominator);
                resetDownbeatTap();
              }}
            >
              {METER_OPTIONS.map((option) => (
                <option value={option.label} key={option.label}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>

          <div className="tap-control">
            <button type="button" onPointerDown={registerTap}>
              <MousePointerClick size={18} />
              TAP
            </button>
            <div>
              <strong>{tapBpm ? `${tapBpm.toFixed(2)} BPM` : "跟着音乐点按"}</strong>
              <span>{tapCount < 4 ? `还需 ${4 - tapCount} 次` : `${tapCount} 次采样`}</span>
            </div>
            <button
              type="button"
              className="tap-reset"
              aria-label="清除 Tap"
              onClick={() => {
                tapTimesRef.current = [];
                setTapCount(0);
                setTapBpm(null);
              }}
            >
              <RefreshCw size={14} />
            </button>
          </div>
        </div>

        <div className="offset-control">
          <div className="offset-head">
            <div>
              <TimerReset size={17} />
              <span>
                <b>Offset 自动对齐</b>
                <small>
                  起音匹配可信度 {Math.round(offsetConfidence * 100)}%
                </small>
              </span>
            </div>
            <div className="input-with-unit compact">
              <input
                type="number"
                value={offsetMs}
                step={1}
                onChange={(event) => setOffsetMs(Number(event.target.value))}
              />
              <em>ms</em>
            </div>
          </div>

          <div className="offset-candidate-grid">
            {activeOffsetCandidates.slice(0, 3).map((candidate, index) => (
              <button
                type="button"
                className={
                  Math.abs(candidate.offset_ms - offsetMs) <= 1
                    ? "is-selected"
                    : ""
                }
                key={`${candidate.offset_ms}-${candidate.delta_ms}-${index}`}
                onClick={() => chooseOffsetCandidate(candidate)}
              >
                <span>{index === 0 ? "A · 自动推荐" : `候选 ${index + 1}`}</span>
                <strong>{candidate.offset_ms}ms</strong>
                <small>
                  {Math.round(candidate.confidence * 100)}% 可信 · 预计误差 ±
                  {Math.round(candidate.estimated_error_ms)}ms
                </small>
                {Math.abs(candidate.offset_ms - offsetMs) <= 1 && (
                  <Check size={14} />
                )}
              </button>
            ))}
          </div>

          <div className="offset-fine-tune">
            <span>精调并立即试听</span>
            <div>
              {[-20, -10, -5, 5, 10, 20].map((delta) => (
                <button
                  type="button"
                  key={delta}
                  onClick={() => {
                    const next = offsetMs + delta;
                    setOffsetMs(next);
                    resetDownbeatTap();
                    startGridAudition(next, meter);
                  }}
                >
                  {delta > 0 ? `+${delta}` : delta}ms
                </button>
              ))}
            </div>
          </div>

          <div className="offset-compare">
            <span>
              A/B：两次试听会使用同一段音乐，只改变节拍点击位置。
            </span>
            <div>
              <button
                type="button"
                onClick={() => {
                  const automatic = activeOffsetCandidates[0];
                  if (automatic) chooseOffsetCandidate(automatic);
                }}
              >
                <AudioLines size={14} /> A 自动
              </button>
              <button
                type="button"
                onClick={() => startGridAudition(offsetMs, meter)}
              >
                <AudioLines size={14} /> B 当前 {offsetMs}ms
              </button>
            </div>
          </div>
        </div>

        <section className="timing-anchor-editor">
          <header>
            <div>
              <strong>变速锚点</strong>
              <small>
                每个锚点从指定毫秒重置拍相位；可先在波形框选，再从选区起点添加。
              </small>
            </div>
            <button type="button" className="button secondary" onClick={addTimingAnchor}>
              <Plus size={15} />
              {selection ? "从选区起点添加" : "添加锚点"}
            </button>
          </header>
          <div className="timing-anchor-list">
            {displayedTimingPoints.map((point, index) => (
              <div className="timing-anchor-row" key={`timing-anchor-${index}`}>
                <span className={`anchor-index ${index === 0 ? "is-root" : ""}`}>
                  {index === 0 ? "主" : index + 1}
                </span>
                <label>
                  <span>位置</span>
                  <div className="input-with-unit compact">
                    <input
                      type="number"
                      step={1}
                      min={index === 0 ? undefined : offsetMs + 1}
                      value={point.offset_ms}
                      onChange={(event) => {
                        const value = Number(event.target.value);
                        if (index === 0) setOffsetMs(value);
                        else updateAnchor(index, "offset_ms", value);
                      }}
                    />
                    <em>ms</em>
                  </div>
                </label>
                <label>
                  <span>BPM</span>
                  <div className="input-with-unit compact">
                    <input
                      type="number"
                      min={1}
                      max={1000}
                      step={0.01}
                      value={point.bpm}
                      onChange={(event) => {
                        const value = Number(event.target.value);
                        if (index === 0) setBpm(value);
                        else updateAnchor(index, "bpm", value);
                      }}
                    />
                    <em>BPM</em>
                  </div>
                </label>
                <label>
                   <span>拍号</span>
                   <select
                     value={meterSignature(
                       point.meter,
                       point.meter_denominator ?? 4,
                     )}
                     onChange={(event) => {
                       const option = METER_OPTIONS.find(
                         (candidate) => candidate.label === event.target.value,
                       );
                       if (!option) return;
                       if (index === 0) {
                         setMeter(option.numerator);
                         setMeterDenominator(option.denominator);
                       } else {
                         updateAnchorMeter(
                           index,
                           option.numerator,
                           option.denominator,
                         );
                       }
                     }}
                   >
                     {METER_OPTIONS.map((option) => (
                       <option value={option.label} key={option.label}>
                         {option.label}
                       </option>
                     ))}
                  </select>
                </label>
                {index > 0 ? (
                  <button
                    type="button"
                    className="anchor-delete"
                    onClick={() =>
                      setTimingPoints((points) =>
                        points.filter((_, pointIndex) => pointIndex !== index),
                      )
                    }
                    aria-label={`删除第 ${index + 1} 个 timing 锚点`}
                  >
                    <Trash2 size={15} />
                  </button>
                ) : (
                  <span className="anchor-root-label">首拍</span>
                )}
              </div>
            ))}
          </div>
        </section>

        <footer className="panel-actions">
          <div className="timing-stat">
            <Gauge size={16} />
            <span>
              {analysis.beats.length.toLocaleString()} 个 beat ·{" "}
              {analysis.candidates.length.toLocaleString()} 个候选起音
            </span>
          </div>
          <button
            type="button"
            className="button primary"
            onClick={() => void submitTiming()}
            disabled={busy || !Number.isFinite(bpm) || bpm <= 1}
          >
            {busy ? (
              <LoaderCircle className="spin" size={17} />
            ) : (
              <CheckCircle2 size={17} />
            )}
            {manifest.timing_confirmed ? "保存 timing" : "确认 timing"}
          </button>
        </footer>
      </section>
    </div>
  );
}
