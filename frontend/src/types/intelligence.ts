export type RegionScope = "all" | "cn" | "global";
export type CollectionMode = "radar" | "topic" | "target";
export type ViewLayout = "ledger" | "folio" | "daily" | "leaderboard";
export type ThemeId = "obsidian-cobalt" | "daylight-archival" | "abyssal-emerald" | "nordic-cobalt";
export type AiProviderMode =
  | "deepseek_primary"
  | "google_primary"
  | "deepseek_only"
  | "google_only"
  | "rules_only";

export type AutoRefreshMinutes = 0 | 15 | 60 | 360 | 1440;

export type SettingsModalTab = "schedules" | "manual" | "settings" | "updater";

export type UpdaterState =
  | "idle"
  | "checking"
  | "up_to_date"
  | "available"
  | "downloading"
  | "downloaded"
  | "installing"
  | "error";

export type UpdaterInstallMode = "self_replace" | "pkg_installer";

export interface AwardInfo {
  shortEvent: string;
  event: string;
  track: string;
  tier: string;
  year: string;
  org: string;
}

export interface GithubTelemetry {
  hasRepo?: boolean;
  repo: string;
  url: string;
  stars: number;
  starsDelta: string;
  forks: number;
  issues: number;
  license: string;
  stack: string[];
  lastCommit: string;
  lastCommitIso?: string;
  postAwardActive: boolean;
  vitalityNote: string;
}

export interface MetricItem {
  label: string;
  value: string;
  refIdx: number;
}

export interface SourceEvidence {
  title: string;
  domain: string;
  url: string;
  httpCode?: number;
  status: string;
  fetchedAt: string;
  quote: string;
  snapshotPath?: string;
}

export interface CurationInfo {
  bookmarked: boolean;
  rating: number;
  notes: string;
  tags: string[];
}

export interface IntelligenceRecord {
  id: string;
  region: "cn" | "global";
  regionLabel: string;
  topic: string;
  name: string;
  subtitle: string;
  summary: string;
  demoUrl?: string;
  videoUrl?: string;
  award: AwardInfo;
  github: GithubTelemetry;
  metrics: MetricItem[];
  sources: SourceEvidence[];
  curation?: CurationInfo;
  createdAt?: string;
  updatedAt?: string;
}

export interface ProjectsListResponse {
  items: IntelligenceRecord[];
  total: number;
  counts: {
    all: number;
    cn: number;
    global: number;
  };
  topics: string[];
}

export interface ScheduleRule {
  id: string;
  name: string;
  region: RegionScope;
  topics: string[];
  cronExpr: string;
  enabled: boolean;
  lastRunAt: string;
  nextRunAt: string;
}

export interface CollectJobProgress {
  jobId: string;
  step: number;
  totalSteps: number;
  stage: "discover" | "extract" | "github_telemetry" | "verify_persist";
  status: "running" | "done" | "failed";
  progress: number;
  message: string;
  addedCount: number;
  addedIds: string[];
}

export interface SystemSettingsView {
  githubTokenMasked: string;
  hasGithubToken: boolean;
  aiProviderMode: AiProviderMode;
  deepseekBaseUrl: string;
  deepseekModel: string;
  hasDeepseekApiKey: boolean;
  deepseekApiKeyMasked: string;
  googleBaseUrl: string;
  googleModel: string;
  hasGoogleApiKey: boolean;
  googleApiKeyMasked: string;
  outboundProxy: string;
  githubLeaderboardAutoMinutes: AutoRefreshMinutes;
  githubUpdateRepo: string;
  autoUpdateCheck: boolean;
  autoUpdateDownload: boolean;
  llmBaseUrl: string;
  llmModel: string;
  hasLlmApiKey: boolean;
  llmApiKeyMasked: string;
  enableCnSources: boolean;
  enableGlobalSources: boolean;
  requestTimeoutSec: number;
}

export interface SettingsUpdatePayload {
  githubToken?: string;
  aiProviderMode?: AiProviderMode;
  deepseekBaseUrl?: string;
  deepseekModel?: string;
  deepseekApiKey?: string;
  googleBaseUrl?: string;
  googleModel?: string;
  googleApiKey?: string;
  outboundProxy?: string;
  githubLeaderboardAutoMinutes?: AutoRefreshMinutes;
  githubUpdateRepo?: string;
  autoUpdateCheck?: boolean;
  autoUpdateDownload?: boolean;
  enableCnSources?: boolean;
  enableGlobalSources?: boolean;
  requestTimeoutSec?: number;
}

export interface HealthStatus {
  online: boolean;
  version: string;
  dbProjectsCount: number;
  activeSchedulesCount: number;
  llmConfigured: boolean;
  githubTokenConfigured: boolean;
}

export interface UpdaterStatus {
  currentVersion: string;
  latestVersion: string;
  releaseTag: string;
  updateAvailable: boolean;
  repo: string;
  autoUpdateCheck: boolean;
  autoUpdateDownload: boolean;
  state: UpdaterState;
  progress: number;
  downloadedBytes: number;
  totalBytes: number;
  assetName: string;
  assetKind: "" | "dmg" | "pkg";
  releaseUrl: string;
  releaseNotes: string;
  publishedAt: string;
  lastCheckedAt: string;
  downloadedPath: string;
  sha256Verified: boolean;
  canSelfReplace: boolean;
  installMode: UpdaterInstallMode;
  message: string;
  error: string;
}

export interface UpdaterInstallResponse {
  ok: boolean;
  mode: UpdaterInstallMode;
  targetPath: string;
  shouldQuitApp: boolean;
  message: string;
}

export interface LinkVerifyItem {
  url: string;
  alive: boolean;
  httpCode: number;
  detail: string;
  hasLocalSnapshot: boolean;
}

export interface LinkVerifyReport {
  projectId: string;
  checkedAt: string;
  aliveCount: number;
  deadCount: number;
  results: LinkVerifyItem[];
}

// v1.1: Daily Real Markdown Archives
export interface DailyArchiveSummary {
  date: string;
  runCount: number;
  projectCount: number;
  cnCount: number;
  globalCount: number;
  lastRunAt: string;
  mdPath: string;
  sizeBytes: number;
  projectIds: string[];
}

export interface DailyArchivesResponse {
  archiveDir: string;
  items: DailyArchiveSummary[];
}

export interface DailyArchiveDetail {
  date: string;
  mdPath: string;
  updatedAt: string;
  projectCount: number;
  runCount: number;
  markdown: string;
  projectIds: string[];
}

// v1.1: Transparent Crawl & AI Audit Trail
export interface RunAuditSummary {
  jobId: string;
  mode: string;
  region: string;
  query: string;
  status: string;
  startedAt: string;
  finishedAt: string;
  durationMs: number;
  discoveredUrlsCount: number;
  fetchedOkCount: number;
  rejectedCount: number;
  aiProviderUsed: string;
  addedCount: number;
  updatedCount: number;
}

export interface UrlAuditLog {
  phase: string;
  url: string;
  httpCode: number;
  outcome: "accepted" | "rejected";
  bytes: number;
  durationMs: number;
  reason: string;
  snapshotPath: string;
  fetchedAt: string;
}

export interface AiAuditEntry {
  projectId: string;
  projectName: string;
  attemptedProviders: string[];
  activeProvider: string;
  status: string;
  acceptedFields: string[];
  rejectedHallucinations: string[];
  note: string;
}

export interface RunAuditDetail {
  summary: RunAuditSummary;
  queriesExecuted: string[];
  urlLogs: UrlAuditLog[];
  aiAudits: AiAuditEntry[];
}

export interface ProjectAuditResponse {
  projectId: string;
  urlLogs: UrlAuditLog[];
  aiAudits: AiAuditEntry[];
}

export interface RawSnapshotView {
  url: string;
  snapshotPath: string;
  revisionCount: number;
  latestText: string;
}

// v1.1: GitHub Live Leaderboard (Zero AI Token Mode)
export type LeaderboardBoard = "total_stars" | "star_growth";
export type LeaderboardSource = "live" | "tracked";
export type LeaderboardWindow = "daily" | "weekly" | "monthly";

export interface GithubLeaderboardItem {
  rank: number;
  repo: string;
  name: string;
  url: string;
  description: string;
  language: string;
  license: string;
  stars: number;
  growthStars: number;
  growthLabel: string;
  forks: number;
  lastActivity: string;
  inVaultProjectId: string;
  sourceUrl: string;
}

export interface GithubLeaderboardResponse {
  board: LeaderboardBoard;
  source: LeaderboardSource;
  window: LeaderboardWindow;
  language: string;
  refreshedAt: string;
  autoRefreshMinutes: AutoRefreshMinutes;
  aiTokensUsed: number;
  items: GithubLeaderboardItem[];
}
