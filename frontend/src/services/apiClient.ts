import { sessionFetch } from "./writeSession";
import {
  AutoRefreshMinutes,
  CollectJobProgress,
  CollectionMode,
  ConcreteSection,
  ContentSection,
  DailyArchiveDetail,
  DailyArchivesResponse,
  DailyArticleCard,
  DailyArticleLink,
  GithubLeaderboardResponse,
  HealthStatus,
  IntelligenceRecord,
  LeaderboardBoard,
  LeaderboardSource,
  LeaderboardWindow,
  LinkVerifyReport,
  LiveSearchResponse,
  LocalModelsProbeResponse,
  ObsidianStatusResponse,
  ObsidianSyncResponse,
  OutputLanguage,
  ProjectAuditResponse,
  ProjectsListResponse,
  RawSnapshotView,
  RegionScope,
  RunAuditDetail,
  RunAuditSummary,
  ScheduleRule,
  SettingsUpdatePayload,
  SystemSettingsView,
  UpdaterInstallResponse,
  UpdaterStatus
} from "../types/intelligence";
import type { ResearchEvidence, ResearchResponse } from "../types/research";
import type { BatchDiligence, BatchHistoryItem, BatchInput, BatchRetry, DiligenceReport, TrackingPatch, WorkspaceEntry, WorkspaceWatchlist } from "../types/workspace";
import { vitalityLabel } from "../researchReading";

declare global {
  interface Window {
    __PROOFVAULT_MACOS__?: boolean;
    __PROOFVAULT_API_BASE__?: string;
    __PROOFVAULT_APP_READY__?: boolean;
    __onProofVaultDirectoryChosen?: (selectedPath: string) => void;
    webkit?: {
      messageHandlers?: {
        saveViewPreference?: { postMessage: (value: Record<string, string>) => void };
        saveFile?: {
          postMessage: (payload: { filename: string; content: string; encoding?: "utf-8" | "base64" }) => void;
        };
        quitForUpdate?: {
          postMessage: (payload: Record<string, never>) => void;
        };
        chooseDirectory?: {
          postMessage: (payload: { currentPath?: string }) => void;
        };
      };
    };
  }
}

export function saveViewPreference(key: string, value: string): void {
  localStorage.setItem(key, value);
  window.webkit?.messageHandlers?.saveViewPreference?.postMessage({ [key]: value });
}

export const DEFAULT_APP_VERSION = "0.1";
export const DEFAULT_GITHUB_UPDATE_REPO = "suiyisuixing/ProofVault";

export function resolveApiBase(): string {
  if (typeof window !== "undefined") {
    if (window.__PROOFVAULT_API_BASE__) {
      return window.__PROOFVAULT_API_BASE__.replace(/\/+$/, "");
    }
    const { protocol, port } = window.location;
    if ((protocol === "http:" || protocol === "https:") && port !== "5178" && port !== "8788") {
      return "/api/v1";
    }
  }
  return "http://127.0.0.1:18765/api/v1";
}

export function describeActiveEngineHost(): string {
  const base = resolveApiBase();
  if (base.startsWith("http://") || base.startsWith("https://")) {
    try {
      return new URL(base).host;
    } catch {
      return "127.0.0.1:18765";
    }
  }
  if (typeof window !== "undefined" && window.location.host) {
    return window.location.host;
  }
  return "127.0.0.1";
}

export function isNativeMacShell(): boolean {
  if (typeof window === "undefined") return false;
  const sp = new URLSearchParams(window.location.search);
  return Boolean(
    window.__PROOFVAULT_MACOS__ ||
      window.webkit?.messageHandlers?.saveFile ||
      sp.get("desktop") === "1"
  );
}

export function canNativePickDirectory(): boolean {
  return Boolean(typeof window !== "undefined" && window.webkit?.messageHandlers?.chooseDirectory);
}

export function requestNativeChooseDirectory(currentPath?: string): Promise<string | null> {
  return new Promise(resolve => {
    if (typeof window === "undefined" || !window.webkit?.messageHandlers?.chooseDirectory) {
      resolve(null);
      return;
    }
    const timeout = setTimeout(() => {
      resolve(null);
    }, 60000);
    window.__onProofVaultDirectoryChosen = (selectedPath: string) => {
      clearTimeout(timeout);
      resolve(selectedPath || null);
    };
    window.webkit.messageHandlers.chooseDirectory.postMessage({ currentPath: currentPath || "" });
  });
}

export async function checkBackendHealth(): Promise<HealthStatus> {
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 1800);
    const res = await sessionFetch(`${resolveApiBase()}/health`, { signal: ctrl.signal });
    clearTimeout(timer);
    if (!res.ok) throw new Error("not ok");
    const data = await res.json();
    return {
      online: data.status === "ok",
      offline: data.offline === true,
      releaseChannel: data.releaseChannel === "trial" ? "trial" : "stable",
      version: typeof data.version === "string" && data.version ? data.version : DEFAULT_APP_VERSION,
      buildId: typeof data.buildId === "string" && /^(source|bundle)-[0-9a-f]{64}$/.test(data.buildId) ? data.buildId : undefined,
      dbProjectsCount: data.dbProjectsCount ?? 0,
      activeSchedulesCount: data.activeSchedulesCount ?? 0,
      llmConfigured: Boolean(data.llmConfigured),
      githubTokenConfigured: Boolean(data.githubTokenConfigured)
    };
  } catch {
    return {
      online: false,
      releaseChannel: "stable",
      version: DEFAULT_APP_VERSION,
      dbProjectsCount: 0,
      activeSchedulesCount: 0,
      llmConfigured: false,
      githubTokenConfigured: false
    };
  }
}

export async function fetchProjects(params: {
  region: RegionScope;
  topic: string;
  q: string;
  onlyActive: boolean;
  sort: "updated" | "stars" | "year";
  section?: ContentSection;
  date?: string;
  dates?: string[];
  signal?: AbortSignal;
  earlyResearch?: boolean;
}): Promise<ProjectsListResponse> {
  const sp = new URLSearchParams();
  sp.set("region", params.region);
  if (params.topic && params.topic !== "全部课题") sp.set("topic", params.topic);
  if (params.q.trim()) sp.set("q", params.q.trim());
  if (params.onlyActive) sp.set("onlyActive", "true");
  sp.set("sort", params.sort);
  if (params.section && params.section !== "all") sp.set("section", params.section);
  if (params.date) sp.set("date", params.date);
  if (params.dates && params.dates.length > 0) sp.set("dates", params.dates.join(","));
  if (params.earlyResearch) sp.set("earlyResearch", "true");

  const res = await sessionFetch(`${resolveApiBase()}/projects?${sp.toString()}`, { signal: params.signal });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function searchLive(
  params: { query: string; region: RegionScope; section: ContentSection; limit?: number; forceRefresh?: boolean; earlyResearch?: boolean },
  signal?: AbortSignal
): Promise<LiveSearchResponse> {
  const res = await sessionFetch(`${resolveApiBase()}/search/live`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    signal,
    body: JSON.stringify({ limit: 50, ...params })
  });
  if (!res.ok) throw await requestError(res);
  return res.json();
}

export async function fetchResearch(signal?: AbortSignal): Promise<ResearchResponse> {
  const res = await sessionFetch(resolveApiBase() + "/research", { signal });
  if (!res.ok) throw await requestError(res);
  return res.json();
}

export async function refreshResearch(signal?: AbortSignal): Promise<ResearchResponse> {
  const res = await sessionFetch(resolveApiBase() + "/research/refresh", { method: "POST", signal });
  if (res.status === 409) throw new Error("另一轮投研采集正在进行，完成后会显示新入库的线索。");
  if (!res.ok) throw await requestError(res);
  return res.json();
}

export async function exportResearchFile(format: "markdown" | "zip"): Promise<void> {
  const res = await sessionFetch(resolveApiBase() + "/research/export?format=" + format);
  if (!res.ok) throw await requestError(res);
  const data = await res.json();
  saveClientFile(data.filename, data.content, data.mimeType, data.encoding === "base64" ? "base64" : "utf-8");
}

export async function saveResearchSnapshot(evidence: Pick<ResearchEvidence, "sha256" | "mimeType"> & { kind: string }): Promise<void> {
  if (!/^[a-f0-9]{64}$/i.test(evidence.sha256)) throw new Error("缺少可核验的快照指纹。");
  const res = await sessionFetch(resolveApiBase() + "/research/snapshots/" + evidence.sha256);
  if (!res.ok) throw await requestError(res);
  const mimeType = evidence.mimeType.split(";", 1)[0].trim().toLowerCase();
  const extensions: Record<string, string> = {
    "application/pdf": "pdf",
    "text/csv": "csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx"
  };
  const extension = extensions[mimeType] || (evidence.kind === "attachment" ? "bin" : "txt");
  const bytes = new Uint8Array(await res.arrayBuffer());
  let contents = "";
  for (let offset = 0; offset < bytes.length; offset += 32768) {
    contents += String.fromCharCode(...bytes.subarray(offset, offset + 32768));
  }
  saveClientFile("ProofVault_" + evidence.sha256 + "." + extension, btoa(contents),
    extensions[mimeType] ? mimeType : "application/octet-stream", "base64");
}

export interface SnapshotPreview {
  sha256: string;
  text: string;
  kind: string;
  nextOffset: number | null;
}

export async function fetchSnapshotPreview(
  sha256: string, { mimeType = "", offset = 0, signal }: {
    mimeType?: string; offset?: number; signal?: AbortSignal;
  } = {},
): Promise<SnapshotPreview> {
  const digest = sha256.toLowerCase();
  if (!/^[a-f0-9]{64}$/.test(digest)) throw new Error("缺少可核验的快照指纹。");
  const query = new URLSearchParams({ mimeType, offset: String(offset) });
  const res = await sessionFetch(`${resolveApiBase()}/research/snapshots/${digest}/preview?${query}`, { signal });
  if (!res.ok) throw await requestError(res);
  const result: SnapshotPreview = await res.json();
  if (result.sha256 !== digest) throw new Error("快照版本与所选指纹不一致。");
  return result;
}

function workspaceProjectPath(id: string): string {
  return "/workspace/projects/" + encodeURIComponent(id);
}

async function requestWorkspace<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await sessionFetch(resolveApiBase() + path, init);
  if (!res.ok) throw await requestError(res);
  return res.json();
}

export function runDiligence(query: string, projectId?: string, signal?: AbortSignal): Promise<WorkspaceEntry> {
  return requestWorkspace("/workspace/diligence", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query: query.trim(), ...(projectId ? { projectId } : {}) }),
    signal
  });
}

export function fetchWorkspaceProject(id: string, signal?: AbortSignal): Promise<WorkspaceEntry> {
  return requestWorkspace(workspaceProjectPath(id), { signal });
}

export function patchWorkspaceTracking(id: string, patch: TrackingPatch): Promise<WorkspaceEntry> {
  return requestWorkspace(workspaceProjectPath(id) + "/tracking", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch)
  });
}

export function fetchWatchlist(signal?: AbortSignal): Promise<WorkspaceWatchlist> {
  return requestWorkspace("/workspace/watchlist", { signal });
}

export function refreshWatchlist(signal?: AbortSignal): Promise<WorkspaceWatchlist> {
  return requestWorkspace("/workspace/watchlist/refresh", { method: "POST", signal });
}

export async function exportDiligenceMemo(id: string, includeNotes = false, {
  expectedCapturedAt, notesRevision, signal,
}: { expectedCapturedAt?: string; notesRevision?: number; signal?: AbortSignal } = {}): Promise<void> {
  const params = new URLSearchParams({ includeNotes: String(includeNotes) });
  if (expectedCapturedAt) params.set("expectedCapturedAt", expectedCapturedAt);
  if (includeNotes && notesRevision !== undefined) params.set("notesRevision", String(notesRevision));
  const data = await requestWorkspace<{ filename: string; content: string; mimeType: string; encoding?: "base64" }>(
    workspaceProjectPath(id) + "/memo?" + params, { signal }
  );
  if (!signal?.aborted) saveClientFile(data.filename, data.content, data.mimeType, data.encoding ?? "utf-8");
}

export function fetchDiligenceExamples(signal?: AbortSignal): Promise<{ items: DiligenceReport[] }> {
  return requestWorkspace("/workspace/examples", { signal });
}

export function runBatchDiligence(input: BatchInput, signal?: AbortSignal): Promise<BatchDiligence> {
  return requestWorkspace("/workspace/batches", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
    signal
  });
}

export function fetchBatchDiligence(id: string, signal?: AbortSignal): Promise<BatchDiligence> {
  return requestWorkspace("/workspace/batches/" + encodeURIComponent(id), { signal });
}

export function fetchBatchHistory(signal?: AbortSignal): Promise<{ items: BatchHistoryItem[] }> {
  return requestWorkspace("/workspace/batches", { signal });
}

export function retryBatchDiligence(
  id: string, input: BatchRetry, operationId: string = crypto.randomUUID(),
): Promise<BatchDiligence> {
  return requestWorkspace("/workspace/batches/" + encodeURIComponent(id) + "/retry", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...input, operationId }),
  });
}

export async function exportDiligenceBrief(scope: "project" | "batch", id: string, {
  expectedCapturedAt, signal,
}: { expectedCapturedAt?: string; signal?: AbortSignal } = {}): Promise<void> {
  const base = scope === "project" ? workspaceProjectPath(id) : "/workspace/batches/" + encodeURIComponent(id);
  const query = scope === "project" && expectedCapturedAt ? "?expectedCapturedAt=" + encodeURIComponent(expectedCapturedAt) : "";
  const data = await requestWorkspace<{ filename: string; content: string; mimeType: string }>(base + "/brief" + query, { signal });
  if (!signal?.aborted) saveClientFile(data.filename, data.content, data.mimeType, "utf-8");
}

export async function patchProjectCuration(
  projectId: string,
  payload: { bookmarked?: boolean; rating?: number; notes?: string; tags?: string[] }
): Promise<IntelligenceRecord> {
  const res = await sessionFetch(`${resolveApiBase()}/projects/${encodeURIComponent(projectId)}/curation`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function verifyProjectLinks(projectId: string): Promise<LinkVerifyReport> {
  const res = await sessionFetch(`${resolveApiBase()}/projects/${encodeURIComponent(projectId)}/verify-links`, {
    method: "POST"
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function createManualProject(payload: {
  url: string;
  extraUrls?: string[];
  region: "auto" | "cn" | "global";
  topic?: string;
  section?: ConcreteSection;
}): Promise<IntelligenceRecord> {
  const res = await sessionFetch(`${resolveApiBase()}/projects/manual`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  if (!res.ok) throw await requestError(res);
  return res.json();
}

export async function startCollectJob(
  payload: {
    mode: CollectionMode;
    region: RegionScope;
    query: string;
    maxItems?: number;
    section?: ContentSection;
    sections?: ConcreteSection[];
    language?: OutputLanguage;
  },
  onProgress: (ev: CollectJobProgress) => void
): Promise<string> {
  const fullBody = {
    mode: payload.mode,
    region: payload.region,
    query: payload.query,
    maxItems: payload.maxItems ?? 18,
    ...(payload.section ? { section: payload.section } : {}),
    ...(payload.sections ? { sections: payload.sections } : {}),
    ...(payload.language ? { language: payload.language } : {})
  };
  const res = await sessionFetch(`${resolveApiBase()}/collect/jobs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(fullBody)
  });
  if (!res.ok) throw await requestError(res);
  const { jobId } = await res.json();
  await followCollectJob(jobId, onProgress);
  return jobId;
}

async function requestError(res: Response): Promise<Error> {
  const { detail } = await res.json().catch(() => ({}));
  const message = Array.isArray(detail) ? detail.map(item => item.msg).join("；") : detail;
  return new Error(typeof message === "string" && message ? message : `HTTP ${res.status}`);
}

export async function runScheduleNow(id: string, onProgress: (ev: CollectJobProgress) => void): Promise<void> {
  const res = await sessionFetch(`${resolveApiBase()}/schedules/${encodeURIComponent(id)}/run-now`, { method: "POST" });
  if (!res.ok) throw await requestError(res);
  const { jobId } = await res.json();
  await followCollectJob(jobId, onProgress);
}

export class CollectProgressUnavailableError extends Error {
  constructor(readonly jobId: string) {
    super(`任务 ${jobId} 已提交，暂时无法确认进度。请在「运行审计记录」查看结果。`);
  }
}

async function followCollectJob(jobId: string, onProgress: (ev: CollectJobProgress) => void): Promise<void> {
  const url = `${resolveApiBase()}/collect/jobs/${encodeURIComponent(jobId)}/stream`;
  await new Promise<void>((resolve, reject) => {
    let lastId = "0";
    let retries = 0;
    function connect() {
      const es = new EventSource(`${url}?after=${lastId}`);
      let timer = setTimeout(disconnected, 6000);
      function stop() {
        clearTimeout(timer);
        es.onerror = null;
        es.onopen = null;
        es.onmessage = null;
        es.close();
      }
      function disconnected() {
        stop();
        if (retries >= 3) {
          reject(new CollectProgressUnavailableError(jobId));
          return;
        }
        setTimeout(connect, 500 * 2 ** retries++);
      }
      function keepAlive() {
        clearTimeout(timer);
        // The server sends a heartbeat every ten seconds, even during slow fetches.
        timer = setTimeout(disconnected, 25000);
      }
      es.onopen = keepAlive;
      es.addEventListener("heartbeat", () => { retries = 0; keepAlive(); });
      es.onmessage = e => {
        let data: CollectJobProgress;
        try { data = JSON.parse(e.data); } catch { return; }
        if (e.lastEventId) lastId = e.lastEventId;
        retries = 0;
        keepAlive();
        onProgress(data);
        if (data.status === "done" || data.status === "failed") {
          stop();
          if (data.status === "failed") reject(new Error(data.message));
          else resolve();
        }
      };
      es.onerror = disconnected;
    }
    connect();
  });
}

export async function fetchSchedules(): Promise<ScheduleRule[]> {
  const res = await sessionFetch(`${resolveApiBase()}/schedules`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  return data.items ?? [];
}

export async function toggleScheduleRule(id: string, enabled: boolean): Promise<ScheduleRule> {
  const res = await sessionFetch(`${resolveApiBase()}/schedules/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled })
  });
  if (!res.ok) throw await requestError(res);
  return res.json();
}

export async function createScheduleRule(payload: {
  name: string;
  region: RegionScope;
  topics: string[];
  cronExpr: string;
}): Promise<ScheduleRule> {
  const res = await sessionFetch(`${resolveApiBase()}/schedules`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, enabled: true })
  });
  if (!res.ok) throw await requestError(res);
  return res.json();
}

export function createDefaultSettings(): SystemSettingsView {
  return {
    githubTokenMasked: "",
    hasGithubToken: false,
    aiProviderMode: "deepseek_primary",
    autoTryModelVersions: true,
    deepseekBaseUrl: "https://api.deepseek.com/v1",
    deepseekModel: "deepseek-flash",
    deepseekCandidateModels: ["deepseek-flash", "deepseek-v4-pro", "deepseek-reasoner"],
    hasDeepseekApiKey: false,
    deepseekApiKeyMasked: "",
    googleBaseUrl: "https://generativelanguage.googleapis.com",
    googleModel: "gemini-3.5-flash-lite",
    googleCandidateModels: [
      "gemini-3.5-flash-lite",
      "gemini-3.8-flash",
      "gemini-4-hydrogen",
      "gemini-3.1-pro",
      "gemini-4-neon",
      "gemini-4-carbon"
    ],
    hasGoogleApiKey: false,
    googleApiKeyMasked: "",
    localLlmBaseUrl: "http://127.0.0.1:11434/v1",
    localLlmModel: "qwen3:8b",
    hasLocalLlmApiKey: false,
    localLlmApiKeyMasked: "",
    outboundProxy: "",
    githubLeaderboardAutoMinutes: 0,
    githubUpdateRepo: DEFAULT_GITHUB_UPDATE_REPO,
    autoUpdateCheck: false,
    autoUpdateDownload: false,
    defaultRegionScope: "all",
    defaultUpdateMaxItems: 18,
    outputLanguage: "zh",
    enabledSections: ["papers", "awards", "github"],
    confirmBeforeUpdate: true,
    auditDefaultExpanded: false,
    obsidianEnabled: false,
    obsidianVaultPath: "",
    obsidianSubfolder: "ProofVault",
    llmBaseUrl: "https://api.deepseek.com/v1",
    llmModel: "deepseek-flash",
    hasLlmApiKey: false,
    llmApiKeyMasked: "",
    enableCnSources: true,
    enableGlobalSources: true,
    researchFeedUrls: null,
    researchFeedDefaults: [],
    requestTimeoutSec: 20
  };
}

function normalizeSettingsView(raw: Partial<SystemSettingsView>): SystemSettingsView {
  const defaults = createDefaultSettings();
  const hasDs = raw.hasDeepseekApiKey ?? raw.hasLlmApiKey ?? false;
  const dsMasked = raw.deepseekApiKeyMasked ?? raw.llmApiKeyMasked ?? "";
  const validIntervals: AutoRefreshMinutes[] = [0, 15, 60, 360, 1440];
  const autoMin = validIntervals.includes(raw.githubLeaderboardAutoMinutes as AutoRefreshMinutes)
    ? (raw.githubLeaderboardAutoMinutes as AutoRefreshMinutes)
    : 0;
  const validSections = (raw.enabledSections ?? defaults.enabledSections).filter(
    (s): s is ConcreteSection => s === "papers" || s === "awards" || s === "github"
  );

  return {
    githubTokenMasked: raw.githubTokenMasked ?? "",
    hasGithubToken: Boolean(raw.hasGithubToken),
    aiProviderMode: raw.aiProviderMode ?? defaults.aiProviderMode,
    autoTryModelVersions: raw.autoTryModelVersions ?? true,
    deepseekBaseUrl: raw.deepseekBaseUrl ?? raw.llmBaseUrl ?? defaults.deepseekBaseUrl,
    deepseekModel: raw.deepseekModel ?? raw.llmModel ?? defaults.deepseekModel,
    deepseekCandidateModels:
      raw.deepseekCandidateModels && raw.deepseekCandidateModels.length > 0
        ? raw.deepseekCandidateModels
        : defaults.deepseekCandidateModels,
    hasDeepseekApiKey: Boolean(hasDs),
    deepseekApiKeyMasked: dsMasked,
    googleBaseUrl: raw.googleBaseUrl ?? defaults.googleBaseUrl,
    googleModel: raw.googleModel ?? defaults.googleModel,
    googleCandidateModels:
      raw.googleCandidateModels && raw.googleCandidateModels.length > 0
        ? raw.googleCandidateModels
        : defaults.googleCandidateModels,
    hasGoogleApiKey: Boolean(raw.hasGoogleApiKey),
    googleApiKeyMasked: raw.googleApiKeyMasked ?? "",
    localLlmBaseUrl: raw.localLlmBaseUrl ?? defaults.localLlmBaseUrl,
    localLlmModel: raw.localLlmModel ?? defaults.localLlmModel,
    hasLocalLlmApiKey: Boolean(raw.hasLocalLlmApiKey),
    localLlmApiKeyMasked: raw.localLlmApiKeyMasked ?? "",
    outboundProxy: raw.outboundProxy ?? "",
    githubLeaderboardAutoMinutes: autoMin,
    githubUpdateRepo: raw.githubUpdateRepo !== undefined ? raw.githubUpdateRepo : DEFAULT_GITHUB_UPDATE_REPO,
    autoUpdateCheck: Boolean(raw.autoUpdateCheck),
    autoUpdateDownload: Boolean(raw.autoUpdateDownload),
    defaultRegionScope:
      raw.defaultRegionScope === "cn" || raw.defaultRegionScope === "global" ? raw.defaultRegionScope : "all",
    defaultUpdateMaxItems:
      typeof raw.defaultUpdateMaxItems === "number" && Number.isInteger(raw.defaultUpdateMaxItems)
      && raw.defaultUpdateMaxItems >= 1 && raw.defaultUpdateMaxItems <= 40
        ? raw.defaultUpdateMaxItems : defaults.defaultUpdateMaxItems,
    outputLanguage:
      raw.outputLanguage === "en" || raw.outputLanguage === "original" ? raw.outputLanguage : "zh",
    enabledSections: validSections.length > 0 ? validSections : defaults.enabledSections,
    confirmBeforeUpdate: raw.confirmBeforeUpdate ?? true,
    auditDefaultExpanded: Boolean(raw.auditDefaultExpanded),
    obsidianEnabled: Boolean(raw.obsidianEnabled),
    obsidianVaultPath: raw.obsidianVaultPath ?? "",
    obsidianSubfolder: raw.obsidianSubfolder ?? "ProofVault",
    llmBaseUrl: raw.llmBaseUrl ?? defaults.llmBaseUrl,
    llmModel: raw.llmModel ?? defaults.llmModel,
    hasLlmApiKey: Boolean(raw.hasLlmApiKey ?? hasDs),
    llmApiKeyMasked: raw.llmApiKeyMasked ?? dsMasked,
    enableCnSources: raw.enableCnSources ?? true,
    enableGlobalSources: raw.enableGlobalSources ?? true,
    researchFeedUrls: raw.researchFeedUrls ?? null,
    researchFeedDefaults: raw.researchFeedDefaults ?? [],
    requestTimeoutSec: raw.requestTimeoutSec ?? 20
  };
}

export async function fetchSettings(): Promise<SystemSettingsView> {
  const res = await sessionFetch(`${resolveApiBase()}/settings`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return normalizeSettingsView(await res.json());
}

export async function updateSettings(payload: SettingsUpdatePayload): Promise<SystemSettingsView> {
  const res = await sessionFetch(`${resolveApiBase()}/settings`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  if (res.ok) {
    return normalizeSettingsView(await res.json());
  }
  throw await requestError(res);
}

// ============================================================================
// v2.0 Local LLM Probing & Obsidian Vault Sync APIs
// ============================================================================

interface ModelPrice {
  id: string;
  note: string;
  prices: { label: string; inputUsdPerMillion: number; outputUsdPerMillion: number }[];
}

export async function fetchModelPrices(): Promise<Record<string, string>> {
  const res = await sessionFetch(`${resolveApiBase()}/llm/catalog`);
  if (!res.ok) throw await requestError(res);
  const catalog: { deepseek: ModelPrice[]; google: ModelPrice[] } = await res.json();
  return Object.fromEntries([...catalog.deepseek, ...catalog.google].map(model => [
    model.id,
    model.prices.length ? model.prices.map(rate =>
      `${rate.label}：输入 $${rate.inputUsdPerMillion} / 输出 $${rate.outputUsdPerMillion}（每百万 tokens）`
    ).join("；") : model.note
  ]));
}

export async function probeLocalLlmModels(baseUrl: string): Promise<LocalModelsProbeResponse> {
  try {
    const sp = new URLSearchParams({ baseUrl: baseUrl.trim() });
    const res = await sessionFetch(`${resolveApiBase()}/llm/local-models?${sp.toString()}`);
    if (res.ok) {
      return res.json();
    }
  } catch {
    // fallback direct local probe if backend is pre-v2.0
  }
  try {
    const clean = baseUrl.trim().replace(/\/+$/, "");
    const res = await fetch(`${clean}/models`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const list: string[] = Array.isArray(data?.data)
      ? data.data.map((m: { id?: string }) => m.id).filter(Boolean)
      : [];
    return { online: true, baseUrl: clean, models: list };
  } catch {
    return {
      online: false,
      baseUrl: baseUrl.trim(),
      models: [],
      detail: "未检测到运行中的本地模型服务（请先启动 Ollama 或 LM Studio）"
    };
  }
}

export async function fetchObsidianStatus(): Promise<ObsidianStatusResponse | null> {
  try {
    const res = await sessionFetch(`${resolveApiBase()}/obsidian/status`);
    if (!res.ok) return null;
    return res.json();
  } catch {
    return null;
  }
}

export async function syncObsidianVault(payload?: {
  vaultPath?: string;
  subfolder?: string;
  dates?: string[];
}): Promise<ObsidianSyncResponse> {
  const res = await sessionFetch(`${resolveApiBase()}/obsidian/sync`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload ?? {})
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `同步 Obsidian 失败（HTTP ${res.status}）` }));
    throw new Error(typeof err.detail === "string" ? err.detail : `同步 Obsidian 失败（HTTP ${res.status}）`);
  }
  return res.json();
}

// ============================================================================
// Daily Archives, Audit Trail & GitHub Leaderboard APIs
// ============================================================================

function archiveFilters(section: ContentSection, region: RegionScope, sections?: ConcreteSection[], earlyResearch?: boolean): string {
  const filters = new URLSearchParams({ section, region });
  if (section === "all" && sections) filters.set("sections", sections.join(","));
  if (earlyResearch) filters.set("earlyResearch", "true");
  return filters.toString();
}

export async function fetchDailyArchives(
  section: ContentSection = "all", region: RegionScope = "all", sections?: ConcreteSection[], earlyResearch?: boolean
): Promise<DailyArchivesResponse> {
  const res = await sessionFetch(`${resolveApiBase()}/archives/daily?${archiveFilters(section, region, sections, earlyResearch)}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchDailyArchiveDetail(
  date: string,
  section: ContentSection = "all",
  region: RegionScope = "all",
  sections?: ConcreteSection[],
  earlyResearch?: boolean,
  softwareOnly?: boolean
): Promise<DailyArchiveDetail> {
  const filters = archiveFilters(section, region, sections, earlyResearch) + (softwareOnly ? "&softwareOnly=true" : "");
  const res = await sessionFetch(`${resolveApiBase()}/archives/daily/${encodeURIComponent(date)}?${filters}`);
  if (res.status === 404) {
    return { date, mdPath: "", updatedAt: "", projectCount: 0, runCount: 0, markdown: "", projectIds: [], articles: [], runs: [] };
  }
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchAuditRuns(date?: string): Promise<RunAuditSummary[]> {
  const qs = date ? `?date=${encodeURIComponent(date)}` : "";
  const res = await sessionFetch(`${resolveApiBase()}/audit/runs${qs}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  return data.items ?? [];
}

export async function fetchRunAuditDetail(jobId: string): Promise<RunAuditDetail> {
  const res = await sessionFetch(`${resolveApiBase()}/audit/runs/${encodeURIComponent(jobId)}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchProjectAudit(projectId: string): Promise<ProjectAuditResponse> {
  const res = await sessionFetch(`${resolveApiBase()}/projects/${encodeURIComponent(projectId)}/audit`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchRawSnapshot(url: string, sha256?: string, signal?: AbortSignal): Promise<RawSnapshotView> {
  const query = new URLSearchParams({ url });
  if (sha256) query.set("sha256", sha256);
  const res = await sessionFetch(`${resolveApiBase()}/snapshots/raw?${query}`, { signal });
  if (!res.ok) throw await requestError(res);
  const result: RawSnapshotView = await res.json();
  if (sha256 && (result.snapshotMatch !== "exact" || result.snapshotSha256 !== sha256)) {
    throw new Error("本次抓取对应的快照版本未能确认。");
  }
  return result;
}

export function runSnapshotLabel(snapshot: RawSnapshotView): string {
  return snapshot.snapshotMatch === "exact"
    ? "本次抓取留存的快照"
    : "该网址最新留存版本，无法确认是本次抓取";
}

export async function fetchGithubLeaderboard(params: {
  board: LeaderboardBoard;
  source: LeaderboardSource;
  window: LeaderboardWindow;
  language: string;
}): Promise<GithubLeaderboardResponse> {
  const sp = new URLSearchParams();
  sp.set("board", params.board);
  sp.set("source", params.source);
  sp.set("window", params.window);
  if (params.language) sp.set("language", params.language);
  const res = await sessionFetch(`${resolveApiBase()}/github/leaderboard?${sp.toString()}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function refreshGithubLeaderboard(params: {
  board: LeaderboardBoard;
  source: LeaderboardSource;
  window: LeaderboardWindow;
  language: string;
}): Promise<GithubLeaderboardResponse> {
  const res = await sessionFetch(`${resolveApiBase()}/github/leaderboard/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params)
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

// ============================================================================
// GitHub Releases Auto-Updater APIs
// ============================================================================

export function createDefaultUpdaterStatus(settings?: SystemSettingsView, currentVersion = DEFAULT_APP_VERSION): UpdaterStatus {
  const repo = settings ? settings.githubUpdateRepo : DEFAULT_GITHUB_UPDATE_REPO;
  const official = repo.toLowerCase() === DEFAULT_GITHUB_UPDATE_REPO.toLowerCase();
  const canSelfReplace = official && isNativeMacShell();
  return {
    currentVersion,
    releaseChannel: "stable",
    latestVersion: currentVersion,
    releaseTag: "",
    updateAvailable: false,
    repo,
    autoUpdateCheck: official && Boolean(settings?.autoUpdateCheck),
    autoUpdateDownload: official && Boolean(settings?.autoUpdateDownload),
    state: "idle",
    progress: 0,
    downloadedBytes: 0,
    totalBytes: 0,
    assetName: "",
    assetKind: "",
    releaseUrl: repo ? `https://github.com/${repo}/releases` : "",
    releaseNotes: "",
    publishedAt: "",
    lastCheckedAt: "",
    downloadedPath: "",
    sha256Verified: false,
    canSelfReplace,
    installMode: canSelfReplace ? "self_replace" : "pkg_installer",
    message: !repo ? "请先填写 GitHub 发布仓库（格式：owner/repo）"
      : official ? "点击「检查最新发版」或「一键拉取并更新」获取最新 GitHub Release" : "非官方仓库仅支持手动检查和下载。",
    error: ""
  };
}

function normalizeUpdaterStatus(raw: Partial<UpdaterStatus>, fallbackVersion = DEFAULT_APP_VERSION): UpdaterStatus {
  const currentVersion = raw.currentVersion || fallbackVersion;
  const repo = typeof raw.repo === "string" ? raw.repo : "";
  const official = repo.toLowerCase() === DEFAULT_GITHUB_UPDATE_REPO.toLowerCase();
  const canSelfReplace = official && raw.releaseChannel !== "trial" && raw.canSelfReplace === true;
  return {
    currentVersion,
    releaseChannel: raw.releaseChannel === "trial" ? "trial" : "stable",
    latestVersion: raw.latestVersion || currentVersion,
    releaseTag: raw.releaseTag ?? "",
    updateAvailable: Boolean(raw.updateAvailable),
    repo,
    autoUpdateCheck: official && raw.autoUpdateCheck === true,
    autoUpdateDownload: official && raw.autoUpdateDownload === true,
    state: raw.state ?? "idle",
    progress: typeof raw.progress === "number" ? Math.max(0, Math.min(100, raw.progress)) : 0,
    downloadedBytes: raw.downloadedBytes ?? 0,
    totalBytes: raw.totalBytes ?? 0,
    assetName: raw.assetName ?? "",
    assetKind: raw.assetKind === "dmg" || raw.assetKind === "pkg" ? raw.assetKind : "",
    releaseUrl: raw.releaseUrl ?? "",
    releaseNotes: raw.releaseNotes ?? "",
    publishedAt: raw.publishedAt ?? "",
    lastCheckedAt: raw.lastCheckedAt ?? "",
    downloadedPath: raw.downloadedPath ?? "",
    sha256Verified: Boolean(raw.sha256Verified),
    canSelfReplace,
    installMode: canSelfReplace && raw.installMode === "self_replace" ? "self_replace" : "pkg_installer",
    message: raw.message ?? "",
    error: raw.error ?? ""
  };
}

export async function fetchUpdaterStatus(fallbackVersion = DEFAULT_APP_VERSION): Promise<UpdaterStatus | null> {
  try {
    const res = await sessionFetch(`${resolveApiBase()}/updater/status`);
    if (!res.ok) return null;
    return normalizeUpdaterStatus(await res.json(), fallbackVersion);
  } catch {
    return null;
  }
}

export async function checkGithubUpdate(repo?: string, fallbackVersion = DEFAULT_APP_VERSION): Promise<UpdaterStatus> {
  const body = repo !== undefined && repo.trim() ? { repo: repo.trim() } : {};
  const res = await sessionFetch(`${resolveApiBase()}/updater/check`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `检查更新失败（HTTP ${res.status}）` }));
    throw new Error(typeof err.detail === "string" ? err.detail : `检查更新失败（HTTP ${res.status}）`);
  }
  return normalizeUpdaterStatus(await res.json(), fallbackVersion);
}

export async function downloadGithubUpdate(fallbackVersion = DEFAULT_APP_VERSION): Promise<UpdaterStatus> {
  const res = await sessionFetch(`${resolveApiBase()}/updater/download`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({})
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `拉取更新包失败（HTTP ${res.status}）` }));
    throw new Error(typeof err.detail === "string" ? err.detail : `拉取更新包失败（HTTP ${res.status}）`);
  }
  return normalizeUpdaterStatus(await res.json(), fallbackVersion);
}

export async function installGithubUpdate(): Promise<UpdaterInstallResponse> {
  const res = await sessionFetch(`${resolveApiBase()}/updater/install`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({})
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `安装更新失败（HTTP ${res.status}）` }));
    throw new Error(typeof err.detail === "string" ? err.detail : `安装更新失败（HTTP ${res.status}）`);
  }
  return res.json();
}

export function requestNativeQuitForUpdate(): void {
  if (window.webkit?.messageHandlers?.quitForUpdate) {
    window.webkit.messageHandlers.quitForUpdate.postMessage({});
  }
}

// ============================================================================
// Editorial Mini-Article Builder & Clean Prose Markdown Generator
// ============================================================================

export function inferRecordSection(r: IntelligenceRecord): ConcreteSection | null {
  if (r.section !== undefined) {
    return r.section;
  }
  if (
    r.paper?.arxivId ||
    r.sources.some(s => s.url.includes("arxiv.org") || s.url.includes("huggingface.co/papers"))
  ) {
    return "papers";
  }
  return r.github.url ? "github" : null;
}

export function sectionDisplayLabel(sec: ConcreteSection | null, lang: OutputLanguage = "zh"): string {
  if (sec === null) return lang === "en" ? "Public sources" : "公开资料";
  if (lang === "en") {
    return sec === "papers" ? "Paper Iteration" : sec === "awards" ? "Competition Award" : "GitHub Open Source";
  }
  return sec === "papers" ? "论文更新迭代" : sec === "awards" ? "比赛获奖精选" : "GitHub 开源项目";
}

function cleanPlainText(text: string): string {
  return text
    .replace(/`+/g, "")
    .replace(/\*\*/g, "")
    .replace(/^#+\s*/gm, "")
    .replace(/^>\s*/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function recordToArticleCard(
  r: IntelligenceRecord,
  lang: OutputLanguage = "zh"
): DailyArticleCard {
  const sec = inferRecordSection(r);
  const primaryUrl =
    r.paper?.absUrl || r.github.url || r.sources[0]?.url || "https://github.com";
  const projectTitle = cleanPlainText(
    r.editorialTitle || (r.subtitle ? `${r.name}：${r.subtitle}` : r.name)
  );
  const awardEvent = cleanPlainText(r.award.event || r.award.shortEvent);
  const awardTier = cleanPlainText(r.award.tier);
  const awardHeading = sec === "awards" && awardTier
    ? [awardEvent, awardTier].filter(value => value && !projectTitle.includes(value)).join(" · ")
    : "";
  const title = awardHeading ? projectTitle + " · " + awardHeading : projectTitle;

  const paragraphs: string[] = [];
  if (r.editorialBody) {
    r.editorialBody
      .split(/\n{2,}/)
      .map(cleanPlainText)
      .filter(Boolean)
      .forEach(p => paragraphs.push(p));
  } else {
    const intro = cleanPlainText(r.summary);
    if (intro) paragraphs.push(intro);

    if (r.paper?.revisionNote) {
      paragraphs.push(cleanPlainText(r.paper.revisionNote));
    } else if (sec === "awards" && (r.award.event || r.award.tier)) {
      const awardLine = [r.award.event || r.award.shortEvent, r.award.track, r.award.tier]
        .filter(Boolean)
        .join(" · ");
      if (awardLine) {
        paragraphs.push(
          lang === "en"
            ? `Recognized in ${awardLine}.`
            : `该项目入选 ${awardLine}。`
        );
      }
    } else if (r.github.url) {
      const stackNote = r.github.stack.length > 0 ? r.github.stack.slice(0, 3).join("、") : "";
      paragraphs.push(
        lang === "en"
          ? `Public repository (${r.github.repo})${stackNote ? ` built with ${stackNote}` : ""}.`
          : `公开仓库 ${r.github.repo}${stackNote ? ` 主要采用 ${stackNote} 构建` : ""}。`
      );
    }
  }

  const highlights: string[] = [];
  const metricHighlightRefs: Record<string, number> = {};
  if (r.paper) {
    const ver =
      r.paper.previousVersion && r.paper.previousVersion !== r.paper.version
        ? `${r.paper.previousVersion} → ${r.paper.version}`
        : r.paper.version;
    highlights.push(`arXiv ${r.paper.arxivId} (${ver})`);
    if (r.paper.updatedAt) highlights.push(`修订于 ${r.paper.updatedAt}`);
  }
  if (r.award.event || r.award.tier) {
    const badge = [r.award.shortEvent || r.award.event, r.award.tier, r.award.year]
      .filter(Boolean)
      .join(" ");
    if (badge && badge !== "通用技术情报") highlights.push(badge);
  }
  if (r.github.url && r.github.stars > 0) {
    highlights.push(
      `Stars ${r.github.stars.toLocaleString()}${
        r.github.starsDelta && !r.github.starsDelta.includes("待累计") ? ` (${r.github.starsDelta})` : ""
      }`
    );
  }
  if (r.github.license && r.github.license !== "—") {
    highlights.push(`协议 ${r.github.license}`);
  }
  r.metrics.slice(0, 3).forEach((metric, index) => {
    if (metric.evidence?.status !== "matched") return;
    const condition = metric.evidence.condition ? ` (${cleanPlainText(metric.evidence.condition)})` : "";
    const label = `${cleanPlainText(metric.label)} ${cleanPlainText(metric.value)}${condition}`;
    metricHighlightRefs[label] = index;
    highlights.push(label);
  });

  const seenUrls = new Set<string>();
  const links: DailyArticleLink[] = [];
  const pushLink = (label: string, url?: string) => {
    if (!url || !/^https?:\/\//i.test(url) || seenUrls.has(url)) return;
    seenUrls.add(url);
    let domain = "";
    try {
      domain = new URL(url).hostname.replace(/^www\./, "");
    } catch {
      domain = "";
    }
    links.push({ label: cleanPlainText(label), url, domain });
  };

  if (r.paper) {
    pushLink(lang === "en" ? `Paper (${r.paper.version})` : `论文主页 (${r.paper.version})`, r.paper.absUrl);
    pushLink(lang === "en" ? "PDF Full Text" : "论文 PDF 全文", r.paper.pdfUrl);
    if (r.paper.codeUrl) pushLink(lang === "en" ? "Code Repository" : "配套开源代码", r.paper.codeUrl);
  }
  if (r.github.url) {
    pushLink(lang === "en" ? `GitHub (${r.github.repo})` : `GitHub 仓库 (${r.github.repo})`, r.github.url);
  }
  r.sources.forEach((s, idx) => {
    pushLink(s.title || `原始出处 ${idx + 1}`, s.url);
  });

  const updatedBadge =
    r.paper?.isUpdated
      ? r.paper.previousVersion
        ? `版本更新 ${r.paper.previousVersion} → ${r.paper.version}`
        : `最新修订 ${r.paper.version}`
      : undefined;

  return {
    id: r.id,
    section: sec,
    sectionLabel: sectionDisplayLabel(sec, lang),
    region: r.region,
    regionLabel: r.region === "cn" ? (lang === "en" ? "China" : "国内") : lang === "en" ? "Global" : "海外",
    title,
    primaryUrl,
    paragraphs: paragraphs.length > 0 ? paragraphs : [title],
    highlights,
    metricHighlightRefs,
    sources: r.sources,
    metrics: r.metrics,
    unverifiedMetrics: r.unverifiedMetrics,
    editorialOrigin: r.editorialBody ? r.editorialOrigin : r.summaryOrigin,
    links,
    updatedBadge,
    eventDate: r.eventDate,
    awardDate: r.awardDate,
    firstCapturedAt: r.firstCapturedAt,
    latestActivityAt: r.latestActivityAt,
    latestCommitAt: r.latestCommitAt,
    latestReleaseAt: r.latestReleaseAt,
    commits30d: r.commits30d,
    activeWeeks90d: r.activeWeeks90d,
    activityObservedAt: r.activityObservedAt,
    activityLimits: r.activityLimits,
    vitality: r.vitality,
    softwareTrack: r.softwareTrack,
    timestamp: (r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || "").slice(0, 16)
  };
}

export function parseMarkdownToArticleCards(
  markdown: string,
  lang: OutputLanguage = "zh"
): DailyArticleCard[] {
  // Strip trailing <details>...</details> audit block before parsing article cards
  const mainPart = markdown.replace(/<details[\s\S]*?<\/details>/gi, "").trim();
  if (!mainPart) return [];

  const blocks = mainPart.split(/\n(?=##+\s+)/).filter(b => /^##+\s+/.test(b.trim()));
  const cards: DailyArticleCard[] = [];

  blocks.forEach((block, idx) => {
    const lines = block.trim().split("\n");
    const headingRaw = lines[0].replace(/^##+\s*/, "").replace(/^\d+\.\s*/, "").trim();
    if (!headingRaw || headingRaw.includes("日期分册") || headingRaw.includes("运行批次")) {
      return;
    }

    let title = headingRaw;
    let primaryUrl = "";
    const headingLink = headingRaw.match(/^\[([^\]]+)\]\((https?:\/\/[^)]+)\)/);
    if (headingLink) {
      title = cleanPlainText(headingLink[1]);
      primaryUrl = headingLink[2];
    } else {
      title = cleanPlainText(headingRaw);
    }

    const paragraphs: string[] = [];
    const highlights: string[] = [];
    const links: DailyArticleLink[] = [];
    const seenUrls = new Set<string>();

    const addLink = (label: string, url: string) => {
      const cleanedUrl = url.replace(/[.,;)]+$/, "");
      if (!/^https?:\/\//i.test(cleanedUrl) || seenUrls.has(cleanedUrl)) return;
      seenUrls.add(cleanedUrl);
      let domain = "";
      try {
        domain = new URL(cleanedUrl).hostname.replace(/^www\./, "");
      } catch {
        domain = "";
      }
      links.push({ label: cleanPlainText(label) || domain || "查看来源", url: cleanedUrl, domain });
      if (!primaryUrl) primaryUrl = cleanedUrl;
    };

    if (primaryUrl) addLink("主来源页面", primaryUrl);

    for (const rawLine of lines.slice(1)) {
      const trimmed = rawLine.trim();
      if (!trimmed || trimmed.startsWith("|")) continue;

      // Extract any [label](url) links on this line
      const mdLinkRegex = /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g;
      let match: RegExpExecArray | null;
      while ((match = mdLinkRegex.exec(trimmed)) !== null) {
        addLink(match[1], match[2]);
      }
      // Extract bare URLs if no markdown links matched
      const bareUrls = trimmed.match(/https?:\/\/[^\s)>`"]+/g) || [];
      bareUrls.forEach(u => addLink("来源直达链接", u));

      // Remove markdown syntax to inspect clean readable sentence
      const readable = trimmed
        .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, "$1")
        .replace(/^[-*•]\s*/, "")
        .replace(/^>\s*/, "")
        .replace(/\*\*/g, "")
        .replace(/`+/g, "")
        .trim();

      if (!readable) continue;
      if (
        readable.startsWith("重点数据：") ||
        readable.startsWith("重点数据:") ||
        readable.startsWith("Key Data:")
      ) {
        readable
          .replace(/^(重点数据[:：]|Key Data:)\s*/, "")
          .split(/\s*·\s*|\s*\|\s*/)
          .map(s => s.trim())
          .filter(Boolean)
          .forEach(h => highlights.push(h));
      } else if (
        readable.startsWith("相关链接：") ||
        readable.startsWith("相关链接:") ||
        readable.startsWith("Links:") ||
        readable.startsWith("可核验来源链接")
      ) {
        // already extracted into clickable links array
      } else if (readable.startsWith("核心介绍：") || readable.startsWith("核心介绍:")) {
        paragraphs.push(readable.replace(/^核心介绍[:：]\s*/, ""));
      } else if (
        readable.startsWith("赛事荣誉：") ||
        readable.startsWith("代码遥测：") ||
        readable.startsWith("所属课题：")
      ) {
        highlights.push(readable);
      } else if (!/^https?:\/\//i.test(readable) && readable.length > 14) {
        paragraphs.push(readable);
      }
    }

    const joined = `${title} ${paragraphs.join(" ")} ${links.map(l => l.url).join(" ")}`;
    const sec: ConcreteSection | null =
      joined.includes("arxiv.org") || joined.includes("论文") || joined.includes("arXiv")
        ? "papers"
        : links.some(link => /^(?:github|gitee)\.com$/.test(link.domain ?? ""))
        ? "github"
        : null;
    const region: "cn" | "global" =
      joined.includes("国内") || joined.includes(".cn") || joined.includes("挑战杯") || joined.includes("gitee")
        ? "cn"
        : "global";

    cards.push({
      id: `md-card-${idx}-${title.slice(0, 16)}`,
      section: sec,
      sectionLabel: sectionDisplayLabel(sec, lang),
      region,
      regionLabel: region === "cn" ? (lang === "en" ? "China" : "国内") : lang === "en" ? "Global" : "海外",
      title,
      primaryUrl: primaryUrl || links[0]?.url || "https://github.com",
      paragraphs: paragraphs.length > 0 ? paragraphs.slice(0, 3) : [title],
      highlights: highlights.slice(0, 5),
      links
    });
  });

  return cards;
}

// ============================================================================
// Save & Clean Editorial Markdown Export Helpers
// ============================================================================

export function saveClientFile(
  filename: string,
  content: string,
  mimeType: string,
  encoding: "utf-8" | "base64" = "utf-8"
): void {
  if (window.webkit?.messageHandlers?.saveFile) {
    window.webkit.messageHandlers.saveFile.postMessage({ filename, content, encoding });
    return;
  }

  let blob: Blob;
  if (encoding === "base64") {
    const bin = atob(content);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    blob = new Blob([bytes], { type: mimeType });
  } else {
    blob = new Blob([content], { type: mimeType });
  }

  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function localCalendarDay(value?: string): string {
  if (value && /^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const date = value ? new Date(value) : new Date();
  if (Number.isNaN(date.getTime())) return value?.slice(0, 10) || "";
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-");
}

export function generateLocalMarkdownBriefing(
  records: IntelligenceRecord[],
  groupByDate = false,
  options?: { language?: OutputLanguage; auditDefaultExpanded?: boolean; runs?: RunAuditSummary[]; date?: string; includeNotes?: boolean }
): { filename: string; content: string } {
  const dateStr = localCalendarDay(options?.date);
  const lang = options?.language ?? "zh";
  const lines: string[] = [
    lang === "en"
      ? `# ${dateStr} ProofVault Daily Intelligence Briefing`
      : `# ${dateStr} 每日精选科技与学术内容`,
    "",
    lang === "en"
      ? `Curated ${records.length} source-verified entries across research paper updates, competition winners, and open-source repositories.`
      : `本篇共收录 ${records.length} 篇经过真实来源核验的精选内容，重点数据与原文链接均可直接点击查阅。`,
    ""
  ];

  const renderArticleList = (list: IntelligenceRecord[], dateHeading?: string) => {
    if (dateHeading) {
      lines.push(`# ${dateHeading} 每日内容（共 ${list.length} 篇）`, "");
    }
    list.forEach((r, index) => {
      const card = recordToArticleCard(r, lang);
      lines.push(`## ${index + 1}. [${card.title}](${card.primaryUrl})`, "");
      const undated = lang === "en" ? "Unverified" : "待核验";
      const moments = lang === "en" ? [
        "Award / publication: " + (r.awardDate || r.eventDate || undated),
        "First capture: " + (r.firstCapturedAt || undated),
        "Last observed commit: " + (r.latestCommitAt || undated),
        "Last observed release: " + (r.latestReleaseAt || undated)
      ] : [
        "获奖/发布日 " + (r.awardDate || r.eventDate || undated),
        "首次捕获日 " + (r.firstCapturedAt || undated),
        "最近提交观测 " + (r.latestCommitAt || undated),
        "最近发版观测 " + (r.latestReleaseAt || undated)
      ];
      if (card.section === "awards") {
        moments.push(vitalityLabel(r.vitality, lang === "en"));
      }
      lines.push(moments.join(" · "), "");
      if (r.activityObservedAt || r.activityLimits?.length) {
        const labels = lang === "en"
          ? ["Observed at", "Commits in 30 days", "Weeks with commits in 90 days", "Observation limits"]
          : ["观测时刻", "近 30 日提交", "近 90 日有提交的周数", "观测限制"];
        lines.push(labels[0] + " " + (r.activityObservedAt || undated), "");
        lines.push(labels[1] + " " + (r.commits30d ?? undated) + " · " + labels[2] + " " + (r.activeWeeks90d ?? undated), "");
        if (r.activityLimits?.length) lines.push(labels[3] + " · " + r.activityLimits.join(" · "), "");
      }
      card.paragraphs.forEach(p => {
        lines.push(p, "");
      });
      if (card.highlights.length > 0) {
        lines.push(
          `${lang === "en" ? "Key Data: " : "重点数据："}${card.highlights.join(" · ")}`,
          ""
        );
      }
      if (card.links.length > 0) {
        const formattedLinks = card.links.map(l => `[${l.label}](${l.url})`).join(" · ");
        lines.push(`${lang === "en" ? "Links: " : "相关链接："}${formattedLinks}`, "");
      }
      if (options?.includeNotes && r.curation?.notes) {
        lines.push(lang === "en" ? "Reading notes" : "研读批注", "", ...r.curation.notes.split(/\r?\n/).map(line => "    " + line), "");
      }
    });
  };

  if (groupByDate) {
    const map = new Map<string, IntelligenceRecord[]>();
    for (const r of records) {
      const d = localCalendarDay(r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || dateStr);
      const arr = map.get(d) || [];
      arr.push(r);
      map.set(d, arr);
    }
    Array.from(map.entries())
      .sort((a, b) => b[0].localeCompare(a[0]))
      .forEach(([d, list]) => renderArticleList(list, d));
  } else {
    renderArticleList(records);
  }

  // Collapsible Run & Crawl Audit Footer inside the .md file itself
  const openAttr = options?.auditDefaultExpanded ? " open" : "";
  lines.push(
    `<details${openAttr}>`,
    `<summary>本日运行与爬取核验记录（共核验 ${records.reduce((acc, r) => acc + r.sources.length, 0)} 条真实网页快照，点击展开）</summary>`,
    ""
  );
  if (options?.runs && options.runs.length > 0) {
    for (const run of options.runs) {
      lines.push(
        `- ${run.startedAt} · 模式 ${run.mode}（范围 ${run.region}） · 抓取成功 ${run.fetchedOkCount} 条 / 拦截无效 ${run.rejectedCount} 条 · 引擎 ${run.aiProviderUsed}`
      );
    }
  } else {
    records.forEach(r => {
      r.sources.forEach(s => {
        lines.push(`- [${s.title}](${s.url}) — ${s.status}（抓取时刻 ${s.fetchedAt}）`);
      });
    });
  }
  lines.push("", "</details>", "");

  return {
    filename: `ProofVault_每日内容_${dateStr}.md`,
    content: lines.join("\n")
  };
}

export async function exportRecordsFile(
  records: IntelligenceRecord[],
  format: "markdown" | "csv" | "json" | "zip",
  backendOnline: boolean,
  options?: {
    dates?: string[];
    section?: ContentSection;
    sections?: ConcreteSection[];
    region?: RegionScope;
    groupByDate?: boolean;
    includeAuditTrail?: boolean;
    language?: OutputLanguage;
    auditDefaultExpanded?: boolean;
    earlyResearch?: boolean;
    softwareOnly?: boolean;
  }
): Promise<void> {
  if (backendOnline) {
    const res = await sessionFetch(`${resolveApiBase()}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        projectIds: options?.dates?.length ? [] : records.map(r => r.id),
        dates: options?.dates ?? [],
        section: options?.section,
        sections: options?.sections,
        region: options?.region,
        groupByDate: options?.groupByDate ?? Boolean(options?.dates?.length),
        includeAuditTrail: options?.includeAuditTrail ?? false,
        ...(options?.earlyResearch ? { earlyResearch: true } : {}),
        ...(options?.softwareOnly ? { softwareOnly: true } : {}),
        format
      })
    });
    if (!res.ok) throw await requestError(res);
    const data = await res.json();
    saveClientFile(
      data.filename,
      data.content,
      data.mimeType || "text/plain;charset=utf-8",
      data.encoding === "base64" ? "base64" : "utf-8"
    );
    return;
  }

  const dateStr = localCalendarDay();
  if (options?.dates?.length) {
    const dates = new Set(options.dates);
    records = records.filter(r => dates.has(localCalendarDay(r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || dateStr)));
  }
  if (format === "zip") throw new Error("ZIP 导出需要连接本地引擎。");
  const includeNotes = !options?.dates?.length && !options?.groupByDate;
  if (format === "markdown") {
    const md = generateLocalMarkdownBriefing(records, options?.groupByDate ?? false, {
      language: options?.language,
      auditDefaultExpanded: options?.auditDefaultExpanded,
      includeNotes
    });
    saveClientFile(`演示样本_${md.filename}`, "# 演示样本预览\n\n" + md.content, "text/markdown;charset=utf-8", "utf-8");
  } else if (format === "json") {
    saveClientFile(
      `ProofVault_演示样本_${dateStr}.json`,
      JSON.stringify(records, null, 2),
      "application/json;charset=utf-8",
      "utf-8"
    );
  } else {
    const header = "日期,板块,项目或论文标题,赛区,课题,奖项或论文版本,GitHub仓库,主链接,Stars,活跃判定,最近提交观测,最近发版观测,近30日提交,近90日有提交的周数,观测时刻,观测限制" + (includeNotes ? ",研读批注" : "");
    const rows = records.map(r => {
      const d = localCalendarDay(r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || dateStr);
      const sec = inferRecordSection(r);
      const badge = r.paper
        ? `arXiv ${r.paper.arxivId} ${r.paper.version}`
        : [r.award.event, r.award.tier].filter(Boolean).join(" ");
      return [
        d,
        sec ?? "",
        r.name,
        r.region,
        r.topic,
        badge,
        r.github.repo,
        r.paper?.absUrl || r.github.url || r.sources[0]?.url || "",
        String(r.github.stars),
        vitalityLabel(r.vitality),
        r.latestCommitAt || "",
        r.latestReleaseAt || "",
        r.commits30d == null ? "" : String(r.commits30d),
        r.activeWeeks90d == null ? "" : String(r.activeWeeks90d),
        r.activityObservedAt || "",
        r.activityLimits?.join(" · ") || "",
        ...(includeNotes ? [r.curation?.notes || ""] : [])
      ]
        .map(cell => {
          const value = /^\s*[=+@-]/.test(cell) ? "'" + cell : cell;
          return `"${value.replace(/"/g, '""')}"`;
        })
        .join(",");
    });
    saveClientFile(`ProofVault_演示样本_${dateStr}.csv`, "\uFEFF" + [header, ...rows].join("\n"), "text/csv;charset=utf-8");
  }
}
