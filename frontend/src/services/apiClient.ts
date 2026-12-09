import {
  AutoRefreshMinutes,
  CollectJobProgress,
  CollectionMode,
  DailyArchiveDetail,
  DailyArchivesResponse,
  GithubLeaderboardResponse,
  HealthStatus,
  IntelligenceRecord,
  LeaderboardBoard,
  LeaderboardSource,
  LeaderboardWindow,
  LinkVerifyReport,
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

declare global {
  interface Window {
    __PROOFVAULT_MACOS__?: boolean;
    __PROOFVAULT_API_BASE__?: string;
    webkit?: {
      messageHandlers?: {
        saveFile?: {
          postMessage: (payload: { filename: string; content: string; encoding?: "utf-8" | "base64" }) => void;
        };
        quitForUpdate?: {
          postMessage: (payload: Record<string, never>) => void;
        };
      };
    };
  }
}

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

export async function checkBackendHealth(): Promise<HealthStatus> {
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 1800);
    const res = await fetch(`${resolveApiBase()}/health`, { signal: ctrl.signal });
    clearTimeout(timer);
    if (!res.ok) throw new Error("not ok");
    const data = await res.json();
    return {
      online: data.status === "ok",
      version: typeof data.version === "string" && data.version ? data.version : "1.0.0",
      dbProjectsCount: data.dbProjectsCount ?? 0,
      activeSchedulesCount: data.activeSchedulesCount ?? 0,
      llmConfigured: Boolean(data.llmConfigured),
      githubTokenConfigured: Boolean(data.githubTokenConfigured)
    };
  } catch {
    return {
      online: false,
      version: "1.0.0",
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
  date?: string;
  dates?: string[];
}): Promise<ProjectsListResponse> {
  const sp = new URLSearchParams();
  sp.set("region", params.region);
  if (params.topic && params.topic !== "全部课题") sp.set("topic", params.topic);
  if (params.q.trim()) sp.set("q", params.q.trim());
  if (params.onlyActive) sp.set("onlyActive", "true");
  sp.set("sort", params.sort);
  if (params.date) sp.set("date", params.date);
  if (params.dates && params.dates.length > 0) sp.set("dates", params.dates.join(","));

  const res = await fetch(`${resolveApiBase()}/projects?${sp.toString()}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function patchProjectCuration(
  projectId: string,
  payload: { bookmarked?: boolean; rating?: number; notes?: string; tags?: string[] }
): Promise<IntelligenceRecord> {
  const res = await fetch(`${resolveApiBase()}/projects/${encodeURIComponent(projectId)}/curation`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function verifyProjectLinks(projectId: string): Promise<LinkVerifyReport> {
  const res = await fetch(`${resolveApiBase()}/projects/${encodeURIComponent(projectId)}/verify-links`, {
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
}): Promise<IntelligenceRecord> {
  const res = await fetch(`${resolveApiBase()}/projects/manual`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
    throw new Error(err.detail || `HTTP ${res.status}`);
  }
  return res.json();
}

export async function startCollectJob(
  payload: {
    mode: CollectionMode;
    region: RegionScope;
    query: string;
    maxItems?: number;
  },
  onProgress: (ev: CollectJobProgress) => void
): Promise<string> {
  const res = await fetch(`${resolveApiBase()}/collect/jobs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, maxItems: payload.maxItems ?? 8 })
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const job = await res.json();
  const jobId: string = job.jobId;

  await new Promise<void>((resolve, reject) => {
    const es = new EventSource(`${resolveApiBase()}/collect/jobs/${encodeURIComponent(jobId)}/stream`);
    es.onmessage = e => {
      try {
        const data: CollectJobProgress = JSON.parse(e.data);
        onProgress(data);
        if (data.status === "done" || data.status === "failed") {
          es.close();
          resolve();
        }
      } catch {
        // ignore ping frames
      }
    };
    es.onerror = () => {
      es.close();
      reject(new Error("SSE 连接中断"));
    };
  });
  return jobId;
}

export async function fetchSchedules(): Promise<ScheduleRule[]> {
  const res = await fetch(`${resolveApiBase()}/schedules`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  return data.items ?? [];
}

export async function toggleScheduleRule(id: string, enabled: boolean): Promise<ScheduleRule> {
  const res = await fetch(`${resolveApiBase()}/schedules/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled })
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function createScheduleRule(payload: {
  name: string;
  region: RegionScope;
  topics: string[];
  cronExpr: string;
}): Promise<ScheduleRule> {
  const res = await fetch(`${resolveApiBase()}/schedules`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, enabled: true })
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export const DEFAULT_GITHUB_UPDATE_REPO = "suiyisuixing/ProofVault";

function normalizeSettingsView(raw: Partial<SystemSettingsView>): SystemSettingsView {
  const hasDs = raw.hasDeepseekApiKey ?? raw.hasLlmApiKey ?? false;
  const dsMasked = raw.deepseekApiKeyMasked ?? raw.llmApiKeyMasked ?? "";
  const validIntervals: AutoRefreshMinutes[] = [0, 15, 60, 360, 1440];
  const autoMin = validIntervals.includes(raw.githubLeaderboardAutoMinutes as AutoRefreshMinutes)
    ? (raw.githubLeaderboardAutoMinutes as AutoRefreshMinutes)
    : 0;
  return {
    githubTokenMasked: raw.githubTokenMasked ?? "",
    hasGithubToken: Boolean(raw.hasGithubToken),
    aiProviderMode: raw.aiProviderMode ?? "deepseek_primary",
    deepseekBaseUrl: raw.deepseekBaseUrl ?? raw.llmBaseUrl ?? "https://api.deepseek.com/v1",
    deepseekModel: raw.deepseekModel ?? raw.llmModel ?? "deepseek-flash",
    hasDeepseekApiKey: Boolean(hasDs),
    deepseekApiKeyMasked: dsMasked,
    googleBaseUrl: raw.googleBaseUrl ?? "https://generativelanguage.googleapis.com",
    googleModel: raw.googleModel ?? "gemini-3.5-flash-lite",
    hasGoogleApiKey: Boolean(raw.hasGoogleApiKey),
    googleApiKeyMasked: raw.googleApiKeyMasked ?? "",
    outboundProxy: raw.outboundProxy ?? "",
    githubLeaderboardAutoMinutes: autoMin,
    githubUpdateRepo: raw.githubUpdateRepo !== undefined ? raw.githubUpdateRepo : DEFAULT_GITHUB_UPDATE_REPO,
    autoUpdateCheck: Boolean(raw.autoUpdateCheck),
    autoUpdateDownload: Boolean(raw.autoUpdateDownload),
    llmBaseUrl: raw.llmBaseUrl ?? "https://api.deepseek.com/v1",
    llmModel: raw.llmModel ?? "deepseek-flash",
    hasLlmApiKey: Boolean(raw.hasLlmApiKey ?? hasDs),
    llmApiKeyMasked: raw.llmApiKeyMasked ?? dsMasked,
    enableCnSources: raw.enableCnSources ?? true,
    enableGlobalSources: raw.enableGlobalSources ?? true,
    requestTimeoutSec: raw.requestTimeoutSec ?? 20
  };
}

export async function fetchSettings(): Promise<SystemSettingsView> {
  const res = await fetch(`${resolveApiBase()}/settings`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return normalizeSettingsView(await res.json());
}

export async function updateSettings(payload: SettingsUpdatePayload): Promise<SystemSettingsView> {
  const res = await fetch(`${resolveApiBase()}/settings`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  if (res.ok) {
    return normalizeSettingsView(await res.json());
  }
  if (res.status === 422) {
    const {
      githubLeaderboardAutoMinutes: _ignored1,
      githubUpdateRepo: _ignored2,
      autoUpdateCheck: _ignored3,
      autoUpdateDownload: _ignored4,
      ...fallbackPayload
    } = payload;
    if (Object.keys(fallbackPayload).length > 0) {
      const retry = await fetch(`${resolveApiBase()}/settings`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(fallbackPayload)
      });
      if (retry.ok) {
        return normalizeSettingsView(await retry.json());
      }
    }
    const err = await res.json().catch(() => ({ detail: "设置参数无效（HTTP 422）" }));
    throw new Error(typeof err.detail === "string" ? err.detail : "设置参数无效（HTTP 422）");
  }
  const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
  throw new Error(typeof err.detail === "string" ? err.detail : `HTTP ${res.status}`);
}

// ============================================================================
// v1.1 APIs: Daily .md Archives, Transparent Crawl/AI Audit, GitHub Leaderboard
// ============================================================================

export async function fetchDailyArchives(): Promise<DailyArchivesResponse> {
  const res = await fetch(`${resolveApiBase()}/archives/daily`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchDailyArchiveDetail(date: string): Promise<DailyArchiveDetail> {
  const res = await fetch(`${resolveApiBase()}/archives/daily/${encodeURIComponent(date)}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchAuditRuns(date?: string): Promise<RunAuditSummary[]> {
  const qs = date ? `?date=${encodeURIComponent(date)}` : "";
  const res = await fetch(`${resolveApiBase()}/audit/runs${qs}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  return data.items ?? [];
}

export async function fetchRunAuditDetail(jobId: string): Promise<RunAuditDetail> {
  const res = await fetch(`${resolveApiBase()}/audit/runs/${encodeURIComponent(jobId)}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchProjectAudit(projectId: string): Promise<ProjectAuditResponse> {
  const res = await fetch(`${resolveApiBase()}/projects/${encodeURIComponent(projectId)}/audit`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchRawSnapshot(url: string): Promise<RawSnapshotView> {
  const res = await fetch(`${resolveApiBase()}/snapshots/raw?url=${encodeURIComponent(url)}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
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
  const res = await fetch(`${resolveApiBase()}/github/leaderboard?${sp.toString()}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function refreshGithubLeaderboard(params: {
  board: LeaderboardBoard;
  window: LeaderboardWindow;
  language: string;
}): Promise<GithubLeaderboardResponse> {
  const res = await fetch(`${resolveApiBase()}/github/leaderboard/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params)
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

// ============================================================================
// v1.2 APIs: GitHub Releases Auto-Updater & One-Click Self-Upgrade
// ============================================================================

export function createDefaultUpdaterStatus(settings?: SystemSettingsView, currentVersion = "1.0.0"): UpdaterStatus {
  const repo = settings ? settings.githubUpdateRepo : DEFAULT_GITHUB_UPDATE_REPO;
  return {
    currentVersion,
    latestVersion: currentVersion,
    releaseTag: "",
    updateAvailable: false,
    repo,
    autoUpdateCheck: settings?.autoUpdateCheck ?? false,
    autoUpdateDownload: settings?.autoUpdateDownload ?? false,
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
    canSelfReplace: isNativeMacShell(),
    installMode: isNativeMacShell() ? "self_replace" : "pkg_installer",
    message: repo ? "点击「检查最新发版」或「一键拉取并更新」获取最新 GitHub Release" : "请先填写 GitHub 发布仓库（格式：owner/repo）",
    error: ""
  };
}

function normalizeUpdaterStatus(raw: Partial<UpdaterStatus>, fallbackVersion = "1.0.0"): UpdaterStatus {
  const currentVersion = raw.currentVersion || fallbackVersion;
  return {
    currentVersion,
    latestVersion: raw.latestVersion || currentVersion,
    releaseTag: raw.releaseTag ?? "",
    updateAvailable: Boolean(raw.updateAvailable),
    repo: raw.repo ?? "",
    autoUpdateCheck: Boolean(raw.autoUpdateCheck),
    autoUpdateDownload: Boolean(raw.autoUpdateDownload),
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
    canSelfReplace: Boolean(raw.canSelfReplace),
    installMode: raw.installMode === "self_replace" ? "self_replace" : "pkg_installer",
    message: raw.message ?? "",
    error: raw.error ?? ""
  };
}

export async function fetchUpdaterStatus(fallbackVersion = "1.0.0"): Promise<UpdaterStatus | null> {
  try {
    const res = await fetch(`${resolveApiBase()}/updater/status`);
    if (!res.ok) return null;
    return normalizeUpdaterStatus(await res.json(), fallbackVersion);
  } catch {
    return null;
  }
}

export async function checkGithubUpdate(repo?: string, fallbackVersion = "1.0.0"): Promise<UpdaterStatus> {
  const body = repo !== undefined && repo.trim() ? { repo: repo.trim() } : {};
  const res = await fetch(`${resolveApiBase()}/updater/check`, {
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

export async function downloadGithubUpdate(fallbackVersion = "1.0.0"): Promise<UpdaterStatus> {
  const res = await fetch(`${resolveApiBase()}/updater/download`, {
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
  const res = await fetch(`${resolveApiBase()}/updater/install`, {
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
// Save & Multi-Date Export Helpers (UTF-8 Text & Base64 ZIP Binary)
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

export function generateLocalMarkdownBriefing(
  records: IntelligenceRecord[],
  groupByDate = false
): { filename: string; content: string } {
  const dateStr = new Date().toISOString().slice(0, 10);
  const lines: string[] = [
    `# ProofVault（证源库）科技情报核验简报 (${dateStr})`,
    "",
    `> 共收录 **${records.length}** 项跨源核验情报（每项奖项与硬指标均绑定原始可点击出处链接，拒绝伪造）。`,
    ""
  ];

  const renderGroup = (list: IntelligenceRecord[], heading?: string) => {
    if (heading) {
      lines.push(`## 日期分册：${heading}（共 ${list.length} 项）`, "");
    }
    lines.push(
      "| 项目名称 | 赛区 | 赛事获奖背书 | GitHub Stars (增速) | 赛后维护状态 | 开源协议 | 核心技术栈 |",
      "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |"
    );
    for (const r of list) {
      lines.push(
        `| **${r.name}** | ${r.region === "cn" ? "国内 CN" : "海外 Global"} | ${[r.award.shortEvent || r.award.event, r.award.tier, r.award.year].filter(Boolean).join(" ") || "通用技术情报"} | ${r.github.url ? `${r.github.stars.toLocaleString()} (${r.github.starsDelta || "已核验"})` : "未关联仓库"} | ${r.github.url ? (r.github.postAwardActive ? "持续活跃" : "赛后休眠") : "—"} | \`${r.github.license || "—"}\` | ${r.github.stack.slice(0, 3).join(", ") || "—"} |`
      );
    }
    lines.push("");
    for (const r of list) {
      lines.push(`### ${r.name}${r.subtitle ? ` — ${r.subtitle}` : ""}`);
      lines.push(`- **所属课题**：${r.topic} · **信源分区**：${r.regionLabel}`);
      if (r.award.event || r.award.tier) {
        lines.push(`- **赛事荣誉**：${[r.award.event, r.award.year, r.award.track, r.award.tier].filter(Boolean).join(" · ")}`);
      }
      if (r.github.url) {
        lines.push(`- **代码遥测**：[${r.github.repo}](${r.github.url}) · Stars: \`${r.github.stars}\` · Forks: \`${r.github.forks}\` · ${r.github.vitalityNote}`);
      }
      lines.push(`- **核心介绍**：${r.summary}`);
      if (r.metrics.length > 0) {
        lines.push("- **核心量化硬数据**：");
        for (const m of r.metrics) {
          lines.push(`  - **${m.label}**：\`${m.value}\` *(对应出处 #${m.refIdx + 1})*`);
        }
      }
      lines.push("- **可核验来源链接与原文快照**：");
      r.sources.forEach((s, idx) => {
        lines.push(`  ${idx + 1}. [${s.title}](${s.url}) — \`${s.status}\` *(抓取于 ${s.fetchedAt})*`);
        lines.push(`     > ${s.quote}`);
      });
      lines.push("");
    }
  };

  if (groupByDate) {
    const map = new Map<string, IntelligenceRecord[]>();
    for (const r of records) {
      const d = (r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || dateStr).slice(0, 10);
      const arr = map.get(d) || [];
      arr.push(r);
      map.set(d, arr);
    }
    Array.from(map.entries())
      .sort((a, b) => b[0].localeCompare(a[0]))
      .forEach(([d, list]) => renderGroup(list, d));
  } else {
    renderGroup(records);
  }

  return {
    filename: `ProofVault_情报核验简报_${dateStr}.md`,
    content: lines.join("\n")
  };
}

export async function exportRecordsFile(
  records: IntelligenceRecord[],
  format: "markdown" | "csv" | "json" | "zip",
  backendOnline: boolean,
  options?: { dates?: string[]; groupByDate?: boolean; includeAuditTrail?: boolean }
): Promise<void> {
  if (backendOnline) {
    try {
      const res = await fetch(`${resolveApiBase()}/export`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          projectIds: options?.dates?.length ? [] : records.map(r => r.id),
          dates: options?.dates ?? [],
          groupByDate: options?.groupByDate ?? Boolean(options?.dates?.length),
          includeAuditTrail: options?.includeAuditTrail ?? false,
          format
        })
      });
      if (res.ok) {
        const data = await res.json();
        saveClientFile(
          data.filename,
          data.content,
          data.mimeType || "text/plain;charset=utf-8",
          data.encoding === "base64" ? "base64" : "utf-8"
        );
        return;
      }
    } catch {
      // fall back to deterministic local export
    }
  }

  const dateStr = new Date().toISOString().slice(0, 10);
  if (format === "markdown" || format === "zip") {
    const md = generateLocalMarkdownBriefing(records, options?.groupByDate ?? true);
    saveClientFile(md.filename, md.content, "text/markdown;charset=utf-8", "utf-8");
  } else if (format === "json") {
    saveClientFile(
      `ProofVault_Export_${dateStr}.json`,
      JSON.stringify(records, null, 2),
      "application/json;charset=utf-8",
      "utf-8"
    );
  } else {
    const header = "日期,项目名称,赛区,课题,赛事全称,奖项等级,年份,GitHub仓库,仓库链接,Stars,赛后活跃,主溯源链接";
    const rows = records.map(r => {
      const d = (r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || dateStr).slice(0, 10);
      return [
        d,
        r.name,
        r.region,
        r.topic,
        r.award.event,
        r.award.tier,
        r.award.year,
        r.github.repo,
        r.github.url,
        String(r.github.stars),
        r.github.postAwardActive ? "是" : "否",
        r.sources[0]?.url ?? ""
      ]
        .map(cell => `"${String(cell).replace(/"/g, '""')}"`)
        .join(",");
    });
    saveClientFile(`ProofVault_Export_${dateStr}.csv`, "\uFEFF" + [header, ...rows].join("\n"), "text/csv;charset=utf-8");
  }
}
