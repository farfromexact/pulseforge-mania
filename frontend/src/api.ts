import type {
  AnalysisResult,
  Chart,
  GenerateChartsRequest,
  GenerateChartsResponse,
  HealthResponse,
  JobRecord,
  LockRangeRequest,
  ProjectDetail,
  ProjectManifest,
  RegenerateRequest,
  TimingUpdate,
} from "./types";

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function parseError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: string; message?: string };
    return body.detail ?? body.message ?? `请求失败（${response.status}）`;
  } catch {
    return `请求失败（${response.status}）`;
  }
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  signal?: AbortSignal,
): Promise<T> {
  const headers = new Headers(init.headers);
  const isForm = init.body instanceof FormData;
  if (!isForm && init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(path, {
    ...init,
    headers,
    signal,
  });

  if (!response.ok) {
    throw new ApiError(await parseError(response), response.status);
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

function isProjectDetail(
  value: ProjectDetail | ProjectManifest,
): value is ProjectDetail {
  return "manifest" in value;
}

export const api = {
  health(signal?: AbortSignal) {
    return request<HealthResponse>("/api/health", {}, signal);
  },

  async listProjects(signal?: AbortSignal): Promise<ProjectManifest[]> {
    const result = await request<
      ProjectManifest[] | { projects: ProjectManifest[] }
    >("/api/projects", {}, signal);
    return Array.isArray(result) ? result : result.projects;
  },

  createProject(input: {
    audio: File;
    title: string;
    artist: string;
    creator: string;
  }) {
    const form = new FormData();
    form.append("file", input.audio);
    form.append("title", input.title);
    form.append("artist", input.artist);
    form.append("creator", input.creator);
    return request<ProjectDetail | ProjectManifest>("/api/projects", {
      method: "POST",
      body: form,
    });
  },

  getProject(projectId: string, signal?: AbortSignal) {
    return request<ProjectDetail>(
      `/api/projects/${encodeURIComponent(projectId)}`,
      {},
      signal,
    );
  },

  audioUrl(projectId: string) {
    return `/api/projects/${encodeURIComponent(projectId)}/audio`;
  },

  analyzeProject(projectId: string) {
    return request<JobRecord>(
      `/api/projects/${encodeURIComponent(projectId)}/analyze`,
      { method: "POST" },
    );
  },

  getJob(jobId: string, signal?: AbortSignal) {
    return request<JobRecord>(
      `/api/jobs/${encodeURIComponent(jobId)}`,
      {},
      signal,
    );
  },

  updateTiming(projectId: string, update: TimingUpdate) {
    return request<AnalysisResult>(
      `/api/projects/${encodeURIComponent(projectId)}/timing`,
      {
        method: "PUT",
        body: JSON.stringify(update),
      },
    );
  },

  generateCharts(projectId: string, input: GenerateChartsRequest) {
    return request<GenerateChartsResponse>(
      `/api/projects/${encodeURIComponent(projectId)}/charts/generate`,
      {
        method: "POST",
        body: JSON.stringify(input),
      },
    );
  },

  regenerateChart(
    projectId: string,
    chartId: string,
    input: RegenerateRequest,
  ) {
    return request<Chart | { chart: Chart }>(
      `/api/projects/${encodeURIComponent(projectId)}/charts/${encodeURIComponent(chartId)}/regenerate`,
      {
        method: "POST",
        body: JSON.stringify(input),
      },
    );
  },

  lockRange(projectId: string, chartId: string, input: LockRangeRequest) {
    return request<Chart | { chart: Chart }>(
      `/api/projects/${encodeURIComponent(projectId)}/charts/${encodeURIComponent(chartId)}/lock`,
      {
        method: "POST",
        body: JSON.stringify(input),
      },
    );
  },

  exportUrl(projectId: string, chartIds: string[]) {
    const query = new URLSearchParams();
    chartIds.forEach((chartId) => query.append("chart_ids", chartId));
    return `/api/projects/${encodeURIComponent(projectId)}/export.osz?${query.toString()}`;
  },

  osuExportUrl(projectId: string, chartId: string) {
    return `/api/projects/${encodeURIComponent(projectId)}/charts/${encodeURIComponent(chartId)}/export.osu`;
  },

  manifestFromCreate(value: ProjectDetail | ProjectManifest) {
    return isProjectDetail(value) ? value.manifest : value;
  },

  chartFromMutation(value: Chart | { chart: Chart }) {
    return "chart" in value ? value.chart : value;
  },
};
