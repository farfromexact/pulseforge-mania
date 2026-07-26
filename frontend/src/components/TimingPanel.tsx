import {
  AlertCircle,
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
  JobRecord,
  ProjectManifest,
  SelectionRange,
  TimingPoint,
  TimingUpdate,
} from "../types";
import { SECTION_LABELS } from "../types";
import { clamp, formatDuration, formatTime, normalizeBpm } from "../utils";
import { WaveformTimeline } from "./WaveformTimeline";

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
  const [tapBpm, setTapBpm] = useState<number | null>(null);
  const [tapCount, setTapCount] = useState(0);
  const [timingPoints, setTimingPoints] = useState<TimingPoint[]>(
    analysis?.timing_points ?? [],
  );
  const tapTimesRef = useRef<number[]>([]);

  useEffect(() => {
    if (!analysis) return;
    setBpm(analysis.bpm);
    setOffsetMs(analysis.offset_ms);
    setMeter(analysis.meter);
    setTimingPoints(analysis.timing_points);
    setTapBpm(null);
    setTapCount(0);
    tapTimesRef.current = [];
  }, [analysis]);

  const candidateBpms = useMemo(() => {
    if (!analysis) return [];
    return [...new Set([analysis.bpm, ...analysis.bpm_candidates])]
      .filter((value) => Number.isFinite(value))
      .slice(0, 4);
  }, [analysis]);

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

  const confidence = Math.round(analysis.confidence * 100);
  const offsetMin = Math.min(-2_000, offsetMs - 500);
  const offsetMax = Math.max(2_000, offsetMs + 500);
  const displayedTimingPoints =
    timingPoints.length > 0
      ? timingPoints.map((point, index) =>
          index === 0 ? { ...point, bpm, offset_ms: offsetMs, meter } : point,
        )
      : [
          {
            bpm,
            offset_ms: offsetMs,
            meter,
            confidence: 1,
            source: "manual" as const,
          },
        ];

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

  const addTimingAnchor = () => {
    const currentPoints =
      timingPoints.length > 0
        ? timingPoints
        : [
            {
              bpm,
              offset_ms: offsetMs,
              meter,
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
            候选 BPM 只是起点。试听节拍、调整 offset，并确认第一拍位置。
          </p>
        </div>
        <div
          className={`confidence-dial ${
            analysis.confidence < 0.65 ? "is-low" : ""
          }`}
          style={{ "--confidence": `${confidence * 3.6}deg` } as React.CSSProperties}
        >
          <div>
            <b>{confidence}%</b>
            <span>{confidenceLabel(analysis.confidence)}</span>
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
        audioUrl={audioUrl}
        durationMs={analysis.duration_ms}
        waveformPeaks={analysis.waveform_peaks}
        beats={analysis.beats}
        selection={selection}
        onSelectionChange={onSelectionChange}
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
              value={meter}
              onChange={(event) => setMeter(Number(event.target.value))}
            >
              {[3, 4, 5, 6, 7, 8].map((value) => (
                <option value={value} key={value}>
                  {value}/4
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
                <b>Offset</b>
                <small>节拍整体相对音频的偏移</small>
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
          <input
            className="accent-range"
            type="range"
            min={offsetMin}
            max={offsetMax}
            step={1}
            value={clamp(offsetMs, offsetMin, offsetMax)}
            onChange={(event) => setOffsetMs(Number(event.target.value))}
          />
          <div className="range-scale">
            <span>{offsetMin}ms</span>
            <span>0</span>
            <span>+{offsetMax}ms</span>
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
                    value={point.meter}
                    onChange={(event) => {
                      const value = Number(event.target.value);
                      if (index === 0) setMeter(value);
                      else updateAnchor(index, "meter", value);
                    }}
                  >
                    {[3, 4, 5, 6, 7, 8].map((value) => (
                      <option value={value} key={value}>
                        {value}/4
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
