import {
  Activity,
  AlertTriangle,
  AudioWaveform,
  CheckCircle2,
  ChevronRight,
  CircleOff,
  Clock3,
  Download,
  FileAudio2,
  FolderOpen,
  Gauge,
  HardDrive,
  LayoutDashboard,
  ListMusic,
  LoaderCircle,
  Menu,
  Music2,
  PanelLeftClose,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Waves,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "./api";
import { ChartWorkspace } from "./components/ChartWorkspace";
import { ImportDialog } from "./components/ImportDialog";
import { TimingPanel } from "./components/TimingPanel";
import type {
  Chart,
  ChartProfile,
  HealthResponse,
  JobRecord,
  ProjectDetail,
  ProjectManifest,
  RegenerateAdjustment,
  SelectionRange,
  TimingUpdate,
  WorkspaceTab,
} from "./types";
import { DEFAULT_PROFILE } from "./types";
import { formatDuration, seededVariant } from "./utils";

type ToastTone = "success" | "error" | "info";

interface ToastState {
  id: number;
  tone: ToastTone;
  title: string;
  message?: string;
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "发生了未知错误";
}

function statusCopy(status: ProjectManifest["analysis_status"]): string {
  switch (status) {
    case "complete":
      return "分析完成";
    case "running":
      return "分析中";
    case "error":
      return "分析失败";
    default:
      return "等待分析";
  }
}

function statusIcon(status: ProjectManifest["analysis_status"]) {
  switch (status) {
    case "complete":
      return <CheckCircle2 size={13} />;
    case "running":
      return <LoaderCircle className="spin" size={13} />;
    case "error":
      return <AlertTriangle size={13} />;
    default:
      return <Clock3 size={13} />;
  }
}

function Sidebar({
  open,
  projects,
  activeId,
  loading,
  health,
  onClose,
  onNew,
  onSelect,
  onRefresh,
}: {
  open: boolean;
  projects: ProjectManifest[];
  activeId: string | null;
  loading: boolean;
  health: HealthResponse | null;
  onClose: () => void;
  onNew: () => void;
  onSelect: (id: string) => void;
  onRefresh: () => void;
}) {
  const [search, setSearch] = useState("");
  const filtered = projects.filter((project) =>
    `${project.title} ${project.artist}`
      .toLocaleLowerCase()
      .includes(search.toLocaleLowerCase()),
  );

  return (
    <>
      {open && (
        <button
          type="button"
          className="sidebar-scrim"
          aria-label="关闭项目栏"
          onClick={onClose}
        />
      )}
      <aside className={`app-sidebar ${open ? "is-open" : ""}`}>
        <header className="brand">
          <span className="brand-mark" aria-hidden="true">
            <AudioWaveform size={21} />
          </span>
          <div>
            <strong>PulseForge</strong>
            <small>MANIA LAB</small>
          </div>
          <button
            type="button"
            className="icon-button sidebar-close"
            aria-label="关闭项目栏"
            onClick={onClose}
          >
            <PanelLeftClose size={18} />
          </button>
        </header>

        <button type="button" className="new-project-button" onClick={onNew}>
          <Plus size={17} />
          导入音乐
          <span>Ctrl N</span>
        </button>

        <div className="sidebar-section-heading">
          <span>本地项目</span>
          <button
            type="button"
            aria-label="刷新项目"
            onClick={onRefresh}
            disabled={loading}
          >
            <RefreshCw className={loading ? "spin" : ""} size={14} />
          </button>
        </div>

        <label className="sidebar-search">
          <Search size={14} />
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="搜索标题或艺术家"
          />
          {search && (
            <button
              type="button"
              aria-label="清除搜索"
              onClick={() => setSearch("")}
            >
              <X size={13} />
            </button>
          )}
        </label>

        <nav className="project-list" aria-label="本地项目">
          {loading && projects.length === 0 ? (
            <>
              <div className="project-skeleton" />
              <div className="project-skeleton" />
              <div className="project-skeleton" />
            </>
          ) : filtered.length > 0 ? (
            filtered.map((project) => (
              <button
                type="button"
                key={project.id}
                className={project.id === activeId ? "is-active" : ""}
                onClick={() => onSelect(project.id)}
              >
                <span className="project-art">
                  <Music2 size={17} />
                  {project.chart_ids.length > 0 && (
                    <i>{project.chart_ids.length}</i>
                  )}
                </span>
                <span className="project-copy">
                  <strong>{project.title}</strong>
                  <small>{project.artist}</small>
                  <em className={`analysis-${project.analysis_status}`}>
                    {statusIcon(project.analysis_status)}
                    {statusCopy(project.analysis_status)}
                  </em>
                </span>
                <ChevronRight size={14} />
              </button>
            ))
          ) : (
            <div className="sidebar-empty">
              <ListMusic size={20} />
              <span>{search ? "没有匹配项目" : "还没有项目"}</span>
            </div>
          )}
        </nav>

        <footer className="sidebar-footer">
          <div className={health ? "service-ok" : "service-offline"}>
            <span />
            <div>
              <strong>{health ? "本地引擎在线" : "后端未连接"}</strong>
              <small>
                {health ? `v${health.version} · 127.0.0.1` : "检查本地服务"}
              </small>
            </div>
          </div>
          <div className="local-badge">
            <HardDrive size={14} />
            完全本地 · 无上传
          </div>
        </footer>
      </aside>
    </>
  );
}

function EmptyWorkspace({ onNew }: { onNew: () => void }) {
  return (
    <main className="empty-workspace">
      <section className="empty-hero">
        <div className="hero-grid" aria-hidden="true">
          <span />
          <span />
          <span />
          <span />
          <i className="note note-one" />
          <i className="note note-two" />
          <i className="note note-three" />
        </div>
        <div className="empty-hero-copy">
          <span className="eyebrow">LOCAL MANIA GENERATOR</span>
          <h1>
            把一首歌，变成
            <br />
            <em>你想打的谱。</em>
          </h1>
          <p>
            识别节拍与段落，用可复现的规则生成 4K / 7K
            谱面。难度和混乱度分开控制，满意的段落可以锁定。
          </p>
          <button type="button" className="button primary xl" onClick={onNew}>
            <FileAudio2 size={19} />
            导入第一首音乐
          </button>
          <span className="hero-privacy">
            <ShieldCheck size={14} />
            音频只留在这台电脑
          </span>
        </div>
      </section>

      <section className="feature-row">
        <article>
          <span className="feature-number">01</span>
          <Waves size={21} />
          <div>
            <strong>快速拍点分析</strong>
            <p>BPM、offset、重拍、强度和候选起音一次缓存。</p>
          </div>
        </article>
        <article>
          <span className="feature-number">02</span>
          <Settings2 size={21} />
          <div>
            <strong>可控 Pattern Grammar</strong>
            <p>难度、混乱、LN、Jack 和 Chord 都有明确约束。</p>
          </div>
        </article>
        <article>
          <span className="feature-number">03</span>
          <Sparkles size={21} />
          <div>
            <strong>按段落继续打磨</strong>
            <p>拖选不满意的位置，局部重生成，不破坏其他部分。</p>
          </div>
        </article>
      </section>

      <div className="unranked-ribbon">
        <ShieldAlert size={15} />
        仅用于个人练习与 Unranked 谱面
      </div>
    </main>
  );
}

function LoadingWorkspace() {
  return (
    <main className="workspace-loading">
      <div className="loading-header skeleton" />
      <div className="loading-wave skeleton" />
      <div className="loading-grid">
        <div className="skeleton" />
        <div className="skeleton" />
      </div>
    </main>
  );
}

function Toast({
  toast,
  onClose,
}: {
  toast: ToastState;
  onClose: () => void;
}) {
  useEffect(() => {
    const timer = window.setTimeout(onClose, 4_500);
    return () => window.clearTimeout(timer);
  }, [onClose, toast.id]);

  return (
    <div className={`toast ${toast.tone}`} role="status">
      <span>
        {toast.tone === "success" ? (
          <CheckCircle2 size={18} />
        ) : toast.tone === "error" ? (
          <AlertTriangle size={18} />
        ) : (
          <Activity size={18} />
        )}
      </span>
      <div>
        <strong>{toast.title}</strong>
        {toast.message && <p>{toast.message}</p>}
      </div>
      <button type="button" aria-label="关闭通知" onClick={onClose}>
        <X size={14} />
      </button>
    </div>
  );
}

function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [projects, setProjects] = useState<ProjectManifest[]>([]);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [project, setProject] = useState<ProjectDetail | null>(null);
  const [projectsLoading, setProjectsLoading] = useState(true);
  const [projectLoading, setProjectLoading] = useState(false);
  const [operation, setOperation] = useState<string | null>(null);
  const [activeJob, setActiveJob] = useState<JobRecord | null>(null);
  const [jobPollAttempt, setJobPollAttempt] = useState(0);
  const [tab, setTab] = useState<WorkspaceTab>("timing");
  const [profile, setProfile] = useState<ChartProfile>(DEFAULT_PROFILE);
  const [variants, setVariants] = useState(3);
  const [selectedChartId, setSelectedChartId] = useState<string | null>(null);
  const [exportIds, setExportIds] = useState<string[]>([]);
  const [selection, setSelection] = useState<SelectionRange | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [fatalError, setFatalError] = useState<string | null>(null);
  const [toast, setToast] = useState<ToastState | null>(null);

  useEffect(() => {
    const handleShortcut = (event: KeyboardEvent) => {
      if (!event.ctrlKey || event.altKey || event.shiftKey) return;
      if (event.key.toLocaleLowerCase() !== "n") return;
      event.preventDefault();
      if (operation == null) setImportOpen(true);
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, [operation]);

  const notify = useCallback(
    (tone: ToastTone, title: string, message?: string) =>
      setToast({ id: Date.now(), tone, title, message }),
    [],
  );

  const refreshProjects = useCallback(async (signal?: AbortSignal) => {
    setProjectsLoading(true);
    try {
      const list = await api.listProjects(signal);
      setProjects(
        [...list].sort(
          (a, b) =>
            new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
        ),
      );
      return list;
    } finally {
      setProjectsLoading(false);
    }
  }, []);

  const loadProject = useCallback(
    async (projectId: string, signal?: AbortSignal) => {
      setProjectLoading(true);
      setFatalError(null);
      try {
        const detail = await api.getProject(projectId, signal);
        setProject(detail);
        return detail;
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") {
          return null;
        }
        setFatalError(errorMessage(error));
        throw error;
      } finally {
        setProjectLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    const controller = new AbortController();
    void Promise.allSettled([
      api
        .health(controller.signal)
        .then(setHealth)
        .catch(() => setHealth(null)),
      refreshProjects(controller.signal)
        .then((list) => {
          if (list.length > 0) {
            setActiveProjectId((current) => current ?? list[0].id);
          }
        })
        .catch((error) => setFatalError(errorMessage(error))),
    ]);
    return () => controller.abort();
  }, [refreshProjects]);

  useEffect(() => {
    if (!activeProjectId) {
      setProject(null);
      return;
    }
    const controller = new AbortController();
    void loadProject(activeProjectId, controller.signal).catch(() => undefined);
    return () => controller.abort();
  }, [activeProjectId, loadProject]);

  useEffect(() => {
    if (!project) return;
    const { manifest, analysis, charts } = project;
    const firstChart = charts[0] ?? null;
    setSelectedChartId((current) =>
      charts.some((chart) => chart.id === current) ? current : firstChart?.id ?? null,
    );
    setExportIds((current) => {
      const valid = current.filter((id) => charts.some((chart) => chart.id === id));
      return valid.length > 0 ? valid : charts.map((chart) => chart.id);
    });
    if (firstChart) {
      setProfile(firstChart.profile);
      setTab(manifest.timing_confirmed ? "chart" : "timing");
    } else {
      setProfile((current) => ({
        ...DEFAULT_PROFILE,
        keys: current.keys,
        seed: current.seed,
      }));
      setTab("timing");
    }
    const firstSection = analysis?.sections[0];
    setSelection((current) => {
      if (
        current &&
        analysis &&
        current.startMs >= 0 &&
        current.endMs <= analysis.duration_ms
      ) {
        return current;
      }
      if (firstSection) {
        return { startMs: firstSection.start_ms, endMs: firstSection.end_ms };
      }
      const duration = analysis?.duration_ms ?? manifest.duration_ms;
      return duration > 0
        ? { startMs: 0, endMs: Math.min(duration, 15_000) }
        : null;
    });
  }, [project?.manifest.id]);

  useEffect(() => {
    if (!activeJob) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const next = await api.getJob(activeJob.id, controller.signal);
        setActiveJob(next);
        if (next.status === "complete") {
          setActiveJob(null);
          await Promise.allSettled([
            loadProject(next.project_id),
            refreshProjects(),
          ]);
          notify("success", "音乐分析完成", "请试听并确认 BPM 与 offset。");
        } else if (next.status === "error" || next.status === "interrupted") {
          setActiveJob(null);
          await Promise.allSettled([
            loadProject(next.project_id),
            refreshProjects(),
          ]);
          notify("error", "音乐分析失败", next.error ?? next.message);
        }
      } catch (error) {
        if (!(error instanceof DOMException && error.name === "AbortError")) {
          notify("error", "无法读取分析进度", errorMessage(error));
          setJobPollAttempt((attempt) => attempt + 1);
        }
      }
    }, ["queued", "running"].includes(activeJob.status) ? 800 : 0);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [activeJob, jobPollAttempt, loadProject, notify, refreshProjects]);

  const selectProject = (id: string) => {
    setActiveProjectId(id);
    setSidebarOpen(false);
  };

  const createProject = async (input: {
    audio: File;
    title: string;
    artist: string;
    creator: string;
  }) => {
    setOperation("import");
    try {
      const created = await api.createProject(input);
      const manifest = api.manifestFromCreate(created);
      setImportOpen(false);
      await refreshProjects();
      setActiveProjectId(manifest.id);
      notify("success", "项目已创建", "正在启动快速分析。");
      try {
        const job = await api.analyzeProject(manifest.id);
        setJobPollAttempt(0);
        setActiveJob(job);
      } catch (analysisError) {
        notify(
          "error",
          "项目已保存，但分析未启动",
          errorMessage(analysisError),
        );
      }
    } catch (error) {
      notify("error", "导入失败", errorMessage(error));
    } finally {
      setOperation(null);
    }
  };

  const analyze = async () => {
    if (!project) return;
    setOperation("analyze");
    try {
      const job = await api.analyzeProject(project.manifest.id);
      setJobPollAttempt(0);
      setActiveJob(job);
      setProject((current) =>
        current
          ? {
              ...current,
              manifest: { ...current.manifest, analysis_status: "running" },
            }
          : current,
      );
    } catch (error) {
      notify("error", "无法启动分析", errorMessage(error));
    } finally {
      setOperation(null);
    }
  };

  const confirmTiming = async (update: TimingUpdate) => {
    if (!project) return;
    const previousChartCount = project.charts.length;
    setOperation("timing");
    try {
      await api.updateTiming(project.manifest.id, update);
      await Promise.all([
        loadProject(project.manifest.id),
        refreshProjects(),
      ]);
      if (previousChartCount > 0) {
        setSelectedChartId(null);
        setExportIds([]);
      }
      setTab("chart");
      notify(
        "success",
        "Timing 已确认",
        previousChartCount > 0
          ? `Timing 已改变，${previousChartCount} 张旧谱已失效，请重新生成。`
          : "现在可以生成第一组谱面变体。",
      );
    } catch (error) {
      notify("error", "Timing 保存失败", errorMessage(error));
    } finally {
      setOperation(null);
    }
  };

  const generate = async () => {
    if (!project) return;
    if (!project.manifest.timing_confirmed) {
      notify("error", "请先确认 timing");
      setTab("timing");
      return;
    }
    setOperation("generate");
    try {
      const result = await api.generateCharts(project.manifest.id, {
        profile,
        variants,
      });
      const first = result.charts[0];
      const refreshed = await loadProject(project.manifest.id);
      await refreshProjects();
      if (first) {
        setSelectedChartId(first.id);
        setExportIds(result.charts.map((chart) => chart.id));
        setProfile({
          ...profile,
          seed: seededVariant(profile.seed),
        });
      }
      if (refreshed) setTab("chart");
      notify(
        "success",
        `已生成 ${result.charts.length} 个变体`,
        "试听后可只重做不满意的段落。",
      );
    } catch (error) {
      notify("error", "谱面生成失败", errorMessage(error));
    } finally {
      setOperation(null);
    }
  };

  const replaceChart = (chart: Chart) => {
    setProject((current) =>
      current
        ? {
            ...current,
            charts: current.charts.map((item) =>
              item.id === chart.id ? chart : item,
            ),
          }
        : current,
    );
  };

  const regenerate = async (
    chartId: string,
    adjustment: RegenerateAdjustment,
    range: SelectionRange,
  ) => {
    if (!project) return;
    setOperation("regenerate");
    try {
      const response = await api.regenerateChart(
        project.manifest.id,
        chartId,
        {
          start_ms: Math.round(range.startMs),
          end_ms: Math.round(range.endMs),
          adjustment,
        },
      );
      replaceChart(api.chartFromMutation(response));
      notify("success", "选区已重生成", "其他段落保持不变。");
    } catch (error) {
      notify("error", "选区重生成失败", errorMessage(error));
    } finally {
      setOperation(null);
    }
  };

  const lockRange = async (
    chartId: string,
    range: SelectionRange,
    locked: boolean,
  ) => {
    if (!project) return;
    setOperation("lock");
    try {
      const response = await api.lockRange(project.manifest.id, chartId, {
        start_ms: Math.round(range.startMs),
        end_ms: Math.round(range.endMs),
        locked,
      });
      replaceChart(api.chartFromMutation(response));
      notify(
        "success",
        locked ? "段落已锁定" : "段落已解锁",
        locked ? "后续重生成不会改动这里。" : undefined,
      );
    } catch (error) {
      notify("error", "锁定操作失败", errorMessage(error));
    } finally {
      setOperation(null);
    }
  };

  const toggleExport = (chartId: string) => {
    setExportIds((current) =>
      current.includes(chartId)
        ? current.filter((id) => id !== chartId)
        : [...current, chartId],
    );
  };

  const exportCharts = () => {
    if (!project || exportIds.length === 0) {
      notify("info", "请至少选择一个谱面");
      return;
    }
    window.location.assign(api.exportUrl(project.manifest.id, exportIds));
  };

  const exportSingleChart = (chartId: string) => {
    if (!project) return;
    window.location.assign(api.osuExportUrl(project.manifest.id, chartId));
  };

  const audioUrl = project ? api.audioUrl(project.manifest.id) : "";
  const canOpenChart = Boolean(project?.analysis && project.manifest.timing_confirmed);

  return (
    <div className="app-shell">
      <Sidebar
        open={sidebarOpen}
        projects={projects}
        activeId={activeProjectId}
        loading={projectsLoading}
        health={health}
        onClose={() => setSidebarOpen(false)}
        onNew={() => setImportOpen(true)}
        onSelect={selectProject}
        onRefresh={() =>
          void refreshProjects().catch((error) =>
            notify("error", "项目刷新失败", errorMessage(error)),
          )
        }
      />

      <div className="app-main">
        <header className="topbar">
          <button
            type="button"
            className="icon-button menu-button"
            aria-label="打开项目栏"
            onClick={() => setSidebarOpen(true)}
          >
            <Menu size={19} />
          </button>

          {project ? (
            <>
              <div className="project-heading">
                <span className="project-mini-art">
                  <AudioWaveform size={18} />
                </span>
                <div>
                  <strong>{project.manifest.title}</strong>
                  <small>
                    {project.manifest.artist} ·{" "}
                    {formatDuration(
                      project.analysis?.duration_ms ??
                        project.manifest.duration_ms,
                    )}
                  </small>
                </div>
              </div>

              <nav className="workspace-tabs" aria-label="工作区">
                <button
                  type="button"
                  className={tab === "timing" ? "is-active" : ""}
                  onClick={() => setTab("timing")}
                >
                  <Clock3 size={15} />
                  拍点
                  {project.manifest.timing_confirmed && <CheckCircle2 size={12} />}
                </button>
                <button
                  type="button"
                  className={tab === "chart" ? "is-active" : ""}
                  onClick={() => canOpenChart && setTab("chart")}
                  disabled={!project.analysis}
                >
                  <LayoutDashboard size={15} />
                  制谱
                  {project.charts.length > 0 && (
                    <span>{project.charts.length}</span>
                  )}
                </button>
              </nav>

              <div className="topbar-actions">
                <span className="unranked-chip">
                  <ShieldAlert size={13} />
                  UNRANKED
                </span>
                {project.charts.length > 0 && (
                  <button
                    type="button"
                    className="button secondary top-export"
                    onClick={exportCharts}
                    disabled={exportIds.length === 0}
                  >
                    <Download size={15} />
                    导出 .osz
                  </button>
                )}
              </div>
            </>
          ) : (
            <>
              <div className="topbar-empty-brand">
                <AudioWaveform size={18} />
                <strong>PulseForge Mania</strong>
              </div>
              <div className="topbar-actions">
                <span className="unranked-chip">
                  <ShieldAlert size={13} />
                  PERSONAL / UNRANKED
                </span>
                <button
                  type="button"
                  className="button secondary top-export"
                  onClick={() => setImportOpen(true)}
                >
                  <Plus size={15} />
                  新项目
                </button>
              </div>
            </>
          )}
        </header>

        {!health && (
          <div className="service-banner">
            <CircleOff size={16} />
            <span>
              本地后端暂未响应。界面仍可浏览，启动 PulseForge 服务后刷新即可。
            </span>
            <button
              type="button"
              onClick={() =>
                void api
                  .health()
                  .then((next) => {
                    setHealth(next);
                    setFatalError(null);
                  })
                  .catch((error) =>
                    notify("error", "仍无法连接", errorMessage(error)),
                  )
              }
            >
              重试
            </button>
          </div>
        )}

        {fatalError && (
          <div className="fatal-banner">
            <AlertTriangle size={16} />
            <span>{fatalError}</span>
            <button type="button" onClick={() => setFatalError(null)}>
              <X size={14} />
            </button>
          </div>
        )}

        {!activeProjectId ? (
          <EmptyWorkspace onNew={() => setImportOpen(true)} />
        ) : projectLoading && !project ? (
          <LoadingWorkspace />
        ) : project ? (
          <main className="workspace">
            {tab === "timing" || !project.analysis ? (
              <TimingPanel
                manifest={project.manifest}
                analysis={project.analysis}
                audioUrl={audioUrl}
                job={activeJob}
                busy={operation != null}
                selection={selection}
                onSelectionChange={setSelection}
                onAnalyze={analyze}
                onConfirm={confirmTiming}
              />
            ) : (
              <ChartWorkspace
                projectId={project.manifest.id}
                analysis={project.analysis}
                audioUrl={audioUrl}
                charts={project.charts}
                selectedChartId={selectedChartId}
                profile={profile}
                variants={variants}
                exportIds={exportIds}
                selection={selection}
                busy={operation != null}
                onProfileChange={setProfile}
                onVariantsChange={setVariants}
                onGenerate={generate}
                onSelectChart={(chartId) => {
                  setSelectedChartId(chartId);
                  const chart = project.charts.find((item) => item.id === chartId);
                  if (chart) setProfile(chart.profile);
                }}
                onToggleExport={toggleExport}
                onSelectionChange={setSelection}
                onRegenerate={regenerate}
                onLock={lockRange}
                onExportOsu={exportSingleChart}
                onExport={exportCharts}
              />
            )}
          </main>
        ) : (
          <LoadingWorkspace />
        )}
      </div>

      <ImportDialog
        open={importOpen}
        busy={operation === "import"}
        onClose={() => operation !== "import" && setImportOpen(false)}
        onSubmit={createProject}
      />

      {toast && <Toast toast={toast} onClose={() => setToast(null)} />}
    </div>
  );
}

export default App;
