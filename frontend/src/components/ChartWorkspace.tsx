import {
  AlertTriangle,
  BarChart3,
  Check,
  ChevronRight,
  CircleGauge,
  Download,
  Flame,
  GitBranch,
  Layers3,
  LayoutGrid,
  LoaderCircle,
  LockKeyhole,
  RefreshCw,
  ShieldCheck,
  Shuffle,
  Sparkles,
  Star,
  UnlockKeyhole,
  Waves,
  Zap,
} from "lucide-react";
import { useMemo, useState } from "react";
import type {
  AnalysisResult,
  Chart,
  ChartProfile,
  RegenerateAdjustment,
  SelectionRange,
} from "../types";
import { SECTION_LABELS, STYLE_LABELS } from "../types";
import { formatTime, rangeOverlaps, shortId } from "../utils";
import { ManiaPreview } from "./ManiaPreview";
import { ProfilePanel } from "./ProfilePanel";
import { WaveformTimeline } from "./WaveformTimeline";

interface ChartWorkspaceProps {
  projectId: string;
  analysis: AnalysisResult;
  audioUrl: string;
  charts: Chart[];
  selectedChartId: string | null;
  profile: ChartProfile;
  variants: number;
  exportIds: string[];
  selection: SelectionRange | null;
  busy: boolean;
  onProfileChange: (profile: ChartProfile) => void;
  onVariantsChange: (variants: number) => void;
  onGenerate: () => Promise<void>;
  onSelectChart: (chartId: string) => void;
  onToggleExport: (chartId: string) => void;
  onSelectionChange: (selection: SelectionRange) => void;
  onRegenerate: (
    chartId: string,
    adjustment: RegenerateAdjustment,
    selection: SelectionRange,
  ) => Promise<void>;
  onLock: (
    chartId: string,
    selection: SelectionRange,
    locked: boolean,
  ) => Promise<void>;
  onExportOsu: (chartId: string) => void;
  onExport: () => void;
}

const ADJUSTMENTS: {
  value: RegenerateAdjustment;
  label: string;
  detail: string;
}[] = [
  { value: "simpler", label: "更简单", detail: "降低密度与手部压力" },
  { value: "harder", label: "更难", detail: "增加合理的局部负担" },
  { value: "cleaner", label: "更规整", detail: "提高 motif 与交互规律" },
  { value: "chaotic", label: "更混乱", detail: "增加轨道和节奏熵" },
  { value: "more_ln", label: "更多 LN", detail: "提高长条覆盖" },
  { value: "less_ln", label: "更少 LN", detail: "改回短键流" },
];

function Metric({
  icon,
  label,
  value,
  detail,
  tone,
}: {
  icon: React.ReactNode;
  label: string;
  value: string;
  detail: string;
  tone?: "lime" | "cyan" | "purple" | "orange";
}) {
  return (
    <article className={`metric-card ${tone ?? ""}`}>
      <span className="metric-icon">{icon}</span>
      <div>
        <span>{label}</span>
        <strong>{value}</strong>
        <small>{detail}</small>
      </div>
    </article>
  );
}

export function ChartWorkspace({
  analysis,
  audioUrl,
  charts,
  selectedChartId,
  profile,
  variants,
  exportIds,
  selection,
  busy,
  onProfileChange,
  onVariantsChange,
  onGenerate,
  onSelectChart,
  onToggleExport,
  onSelectionChange,
  onRegenerate,
  onLock,
  onExportOsu,
  onExport,
}: ChartWorkspaceProps) {
  const [currentTimeMs, setCurrentTimeMs] = useState(0);
  const [adjustment, setAdjustment] =
    useState<RegenerateAdjustment>("cleaner");
  const selectedChart =
    charts.find((chart) => chart.id === selectedChartId) ?? charts[0] ?? null;

  const regionLocked = useMemo(() => {
    if (!selectedChart || !selection) return false;
    return selectedChart.locked_ranges.some(
      (range) =>
        range.start_ms <= selection.startMs && range.end_ms >= selection.endMs,
    );
  }, [selectedChart, selection]);

  const selectedSection = useMemo(() => {
    if (!selection) return null;
    return analysis.sections.find(
      (section) =>
        rangeOverlaps(
          section.start_ms,
          section.end_ms,
          selection.startMs,
          selection.endMs,
        ),
    );
  }, [analysis.sections, selection]);

  const quality = selectedChart?.quality;
  const lnPercent =
    quality && quality.note_count > 0
      ? Math.round((quality.ln_count / quality.note_count) * 100)
      : 0;

  return (
    <div className="chart-workspace">
      {charts.length > 0 && (
        <section className="variant-bar panel">
          <header>
            <div>
              <span className="eyebrow">GENERATED VARIANTS</span>
              <strong>比较手感，不必接受第一个结果</strong>
            </div>
            <button
              type="button"
              className="button secondary compact-button"
              onClick={onExport}
              disabled={exportIds.length === 0}
            >
              <Download size={15} />
              导出所选 {exportIds.length > 0 ? `(${exportIds.length})` : ""}
            </button>
          </header>
          <div className="variant-list">
            {charts.map((chart, index) => {
              const active = selectedChart?.id === chart.id;
              const checked = exportIds.includes(chart.id);
              return (
                <article
                  key={chart.id}
                  className={`variant-card ${active ? "is-active" : ""}`}
                >
                  <button
                    type="button"
                    className="variant-select"
                    onClick={() => onSelectChart(chart.id)}
                  >
                    <span className="variant-index">0{index + 1}</span>
                    <div>
                      <strong>{chart.profile.name}</strong>
                      <small>
                        Seed {chart.profile.seed} · Rev {chart.revision}
                      </small>
                    </div>
                    <dl>
                      <div>
                        <dt>NPS</dt>
                        <dd>{chart.quality.average_nps.toFixed(1)}</dd>
                      </div>
                      <div>
                        <dt>Chaos</dt>
                        <dd>{chart.quality.chaos_score.toFixed(0)}</dd>
                      </div>
                    </dl>
                    <ChevronRight size={16} />
                  </button>
                  <label className="export-check" title="加入导出">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => onToggleExport(chart.id)}
                    />
                    <span>{checked && <Check size={12} />}</span>
                  </label>
                </article>
              );
            })}
          </div>
        </section>
      )}

      <div className="chart-columns">
        <aside className="profile-column">
          <ProfilePanel
            profile={profile}
            variants={variants}
            busy={busy}
            onProfileChange={onProfileChange}
            onVariantsChange={onVariantsChange}
            onGenerate={onGenerate}
          />
        </aside>

        <main className="chart-stage-column">
          {!selectedChart ? (
            <section className="chart-empty panel">
              <div className="empty-grid-icon" aria-hidden="true">
                <LayoutGrid size={30} />
              </div>
              <span className="eyebrow">READY TO ARRANGE</span>
              <h2>分析完成，现在决定它该怎么打</h2>
              <p>
                左侧只需要设置键数、难度和混乱度。高级约束已经给出安全默认值，
                第一次建议生成三个变体比较。
              </p>
              <div className="empty-guides">
                <span>
                  <ShieldCheck size={15} />
                  硬约束自动保护手感
                </span>
                <span>
                  <Shuffle size={15} />
                  Seed 可复现
                </span>
                <span>
                  <GitBranch size={15} />
                  4K / 7K 独立 Pattern Pack
                </span>
              </div>
            </section>
          ) : (
            <>
              <WaveformTimeline
                audioUrl={audioUrl}
                durationMs={analysis.duration_ms}
                waveformPeaks={analysis.waveform_peaks}
                beats={analysis.beats}
                selection={selection}
                lockedRanges={selectedChart.locked_ranges}
                onSelectionChange={onSelectionChange}
                onTimeChange={setCurrentTimeMs}
                compact
              />

              <section className="chart-title-row">
                <div>
                  <span className="eyebrow">ACTIVE CHART</span>
                  <h2>
                    {selectedChart.profile.keys}K ·{" "}
                    {STYLE_LABELS[selectedChart.profile.style].label}
                    {selectedChart.profile.secondary_style
                      ? ` + ${
                          STYLE_LABELS[selectedChart.profile.secondary_style]
                            .label
                        }`
                      : ""}
                  </h2>
                  <p>
                    #{shortId(selectedChart.id)} · Seed{" "}
                    {selectedChart.profile.seed} · Revision{" "}
                    {selectedChart.revision} · Lv.
                    {selectedChart.profile.difficulty}
                  </p>
                </div>
                <div className="chart-title-actions">
                  <button
                    type="button"
                    className="button secondary compact-button"
                    onClick={() => onExportOsu(selectedChart.id)}
                    disabled={Boolean(quality?.hard_errors.length)}
                  >
                    <Download size={14} />
                    单独导出 .osu
                  </button>
                  <span
                    className={`status-pill ${
                      quality?.hard_errors.length ? "danger" : "success"
                    }`}
                  >
                    {quality?.hard_errors.length ? (
                      <>
                        <AlertTriangle size={14} />
                        {quality.hard_errors.length} 个硬错误
                      </>
                    ) : (
                      <>
                        <ShieldCheck size={14} />
                        结构验证通过
                      </>
                    )}
                  </span>
                </div>
              </section>

              {quality && (
                <section className="metric-grid">
                  <Metric
                    icon={<Layers3 size={18} />}
                    label="音符"
                    value={quality.note_count.toLocaleString()}
                    detail={`${quality.ln_count} LN · ${lnPercent}%`}
                    tone="lime"
                  />
                  <Metric
                    icon={<Zap size={18} />}
                    label="平均 / 峰值 NPS"
                    value={`${quality.average_nps.toFixed(
                      1,
                    )} / ${quality.peak_nps.toFixed(0)}`}
                    detail={
                      quality.target_peak_nps > 0
                        ? `持续 ${quality.sustained_nps.toFixed(
                            1,
                          )} · 目标 ${quality.target_average_nps.toFixed(
                            1,
                          )}/${quality.target_peak_nps.toFixed(
                            1,
                          )} · 负载 Lv.${quality.difficulty_score.toFixed(1)}`
                        : `旧版谱面 · 负载 Lv.${quality.difficulty_score.toFixed(
                            1,
                          )}，重新生成后显示目标`
                    }
                    tone="cyan"
                  />
                  <Metric
                    icon={<Shuffle size={18} />}
                    label="混乱度"
                    value={quality.chaos_score.toFixed(1)}
                    detail={`轨道 ${quality.lane_entropy.toFixed(
                      2,
                    )} · 节奏 ${quality.rhythm_entropy.toFixed(2)}`}
                    tone="purple"
                  />
                  <Metric
                    icon={<Flame size={18} />}
                    label="Jack / Chord"
                    value={`${quality.max_jack} / ${Math.round(
                      quality.chord_ratio * 100,
                    )}%`}
                    detail={
                      quality.target_peak_nps > 0
                        ? `最大 ${
                            quality.max_chord_size
                          } 键 · 快速重叠 ${Math.round(
                            quality.fast_overlap_ratio * 100,
                          )}%`
                        : `最大 ${quality.max_chord_size} 键 · 旧版谱面`
                    }
                    tone="orange"
                  />
                </section>
              )}

              <div className="preview-and-inspector">
                <ManiaPreview
                  chart={selectedChart}
                  bpm={analysis.bpm}
                  currentTimeMs={currentTimeMs}
                  durationMs={analysis.duration_ms}
                  selection={selection}
                  sections={analysis.sections}
                />

                <aside className="region-inspector panel">
                  <header>
                    <div>
                      <span className="eyebrow">SECTION LAB</span>
                      <strong>局部重生成</strong>
                    </div>
                    {regionLocked ? (
                      <span className="status-pill locked">
                        <LockKeyhole size={13} />
                        已锁定
                      </span>
                    ) : (
                      <span className="status-pill neutral">可编辑</span>
                    )}
                  </header>

                  {selection ? (
                    <>
                      <div className="selection-card">
                        <div>
                          <span>选区</span>
                          <strong className="mono">
                            {formatTime(selection.startMs)}
                          </strong>
                        </div>
                        <span>→</span>
                        <div>
                          <span>结束</span>
                          <strong className="mono">
                            {formatTime(selection.endMs)}
                          </strong>
                        </div>
                      </div>
                      {selectedSection && (
                        <div className="section-context">
                          <i
                            style={{
                              width: `${Math.round(
                                selectedSection.intensity * 100,
                              )}%`,
                            }}
                          />
                          <span>
                            {SECTION_LABELS[selectedSection.label]} · 强度{" "}
                            {Math.round(selectedSection.intensity * 100)}
                          </span>
                        </div>
                      )}

                      <div className="adjustment-grid">
                        {ADJUSTMENTS.map((item) => (
                          <button
                            type="button"
                            key={item.value}
                            className={
                              adjustment === item.value ? "is-selected" : ""
                            }
                            onClick={() => setAdjustment(item.value)}
                            disabled={regionLocked}
                          >
                            <strong>{item.label}</strong>
                            <small>{item.detail}</small>
                          </button>
                        ))}
                      </div>

                      <button
                        type="button"
                        className="button primary regenerate-button"
                        disabled={busy || regionLocked}
                        onClick={() =>
                          void onRegenerate(
                            selectedChart.id,
                            adjustment,
                            selection,
                          )
                        }
                      >
                        {busy ? (
                          <LoaderCircle className="spin" size={17} />
                        ) : (
                          <RefreshCw size={17} />
                        )}
                        只重生成这个选区
                      </button>

                      <button
                        type="button"
                        className="button secondary lock-button"
                        disabled={busy}
                        onClick={() =>
                          void onLock(
                            selectedChart.id,
                            selection,
                            !regionLocked,
                          )
                        }
                      >
                        {regionLocked ? (
                          <UnlockKeyhole size={16} />
                        ) : (
                          <LockKeyhole size={16} />
                        )}
                        {regionLocked ? "解除选区锁定" : "锁定满意段落"}
                      </button>
                    </>
                  ) : (
                    <div className="inspector-empty">
                      <Waves size={22} />
                      <p>在上方波形拖出一段，再调整这部分的编排。</p>
                    </div>
                  )}
                </aside>
              </div>

              {analysis.sections.length > 0 && (
                <section className="section-jump panel">
                  <header>
                    <span>
                      <BarChart3 size={16} />
                      段落导航
                    </span>
                    <small>点击后可试听、重生成或锁定</small>
                  </header>
                  <div>
                    {analysis.sections.map((section) => {
                      const metric = quality?.section_metrics.find(
                        (item) => item.section_id === section.id,
                      );
                      const active =
                        selection?.startMs === section.start_ms &&
                        selection.endMs === section.end_ms;
                      const locked = selectedChart.locked_ranges.some((range) =>
                        rangeOverlaps(
                          range.start_ms,
                          range.end_ms,
                          section.start_ms,
                          section.end_ms,
                        ),
                      );
                      return (
                        <button
                          type="button"
                          key={section.id}
                          className={active ? "is-selected" : ""}
                          onClick={() =>
                            onSelectionChange({
                              startMs: section.start_ms,
                              endMs: section.end_ms,
                            })
                          }
                        >
                          <i
                            style={{
                              height: `${25 + section.intensity * 75}%`,
                            }}
                          />
                          <span>
                            <strong>{SECTION_LABELS[section.label]}</strong>
                            <small>{formatTime(section.start_ms)}</small>
                          </span>
                          {metric && (
                            <em>
                              {metric.average_nps.toFixed(1)} NPS
                              <b>{metric.chaos_score.toFixed(0)} C</b>
                            </em>
                          )}
                          {locked && <LockKeyhole size={12} />}
                        </button>
                      );
                    })}
                  </div>
                </section>
              )}

              {quality &&
                (quality.warnings.length > 0 ||
                  quality.auto_repairs.length > 0 ||
                  quality.quantization_error_p95_ms > 0 ||
                  quality.star_rating != null) && (
                  <section className="quality-details panel">
                    <header>
                      <div>
                        <span className="eyebrow">QUALITY REPORT</span>
                        <strong>生成报告</strong>
                      </div>
                      <div className="quality-summary">
                        {quality.star_rating != null && (
                          <span
                            className="official-rating"
                            title={
                              quality.calculator_version ??
                              "官方难度计算器版本未知"
                            }
                          >
                            <Star size={14} fill="currentColor" />
                            {quality.star_rating.toFixed(2)}★
                            <small>只读参考</small>
                          </span>
                        )}
                        <span>
                          <CircleGauge size={15} />
                          P95 量化误差{" "}
                          {quality.quantization_error_p95_ms.toFixed(1)} ms
                        </span>
                      </div>
                    </header>
                    <div className="report-columns">
                      <div>
                        <h4>提醒</h4>
                        {quality.warnings.length ? (
                          quality.warnings.map((warning) => (
                            <p key={warning}>
                              <AlertTriangle size={14} />
                              {warning}
                            </p>
                          ))
                        ) : (
                          <p className="report-good">
                            <ShieldCheck size={14} />
                            没有额外提醒
                          </p>
                        )}
                      </div>
                      <div>
                        <h4>自动修复</h4>
                        {quality.auto_repairs.length ? (
                          quality.auto_repairs.map((repair) => (
                            <p key={repair}>
                              <Sparkles size={14} />
                              {repair}
                            </p>
                          ))
                        ) : (
                          <p className="report-good">
                            <ShieldCheck size={14} />
                            无需局部修复
                          </p>
                        )}
                      </div>
                    </div>
                  </section>
                )}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
