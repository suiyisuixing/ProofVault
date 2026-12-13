import type { ResearchCategory } from "./workspace";
import type { ProjectEvidenceFields } from "./research";

export type RegionScope = "all" | "cn" | "global";
export type CollectionMode = "radar" | "topic" | "target";
export type ContentSection = "all" | "papers" | "awards" | "github";
export type ConcreteSection = "papers" | "awards" | "github";
export type OutputLanguage = "zh" | "en" | "original";

export type ViewLayout =
  | "diligence"
  | "daily"
  | "ledger"
  | "leaderboard"
  | "folio"
  | "audit";

export type ThemeId = "system" | "obsidian-cobalt" | "daylight-archival" | "abyssal-emerald" | "nordic-cobalt";

export type AiProviderMode =
  | "deepseek_primary"
  | "google_primary"
  | "local_primary"
  | "deepseek_only"
  | "google_only"
  | "local_only"
  | "rules_only";

export type AutoRefreshMinutes = 0 | 15 | 60 | 360 | 1440;

export type SettingsModalTab =
  | "sources"
  | "content"
  | "models"
  | "obsidian"
  | "schedules"
  | "manual"
  | "updater"
  | "settings";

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

export interface PaperInfo {
  arxivId: string;
  version: string;
  previousVersion?: string;
  isUpdated: boolean;
  authors: string[];
  venue: string;
  publishedAt: string;
  updatedAt: string;
  revisionNote: string;
  pdfUrl: string;
  absUrl: string;
  codeUrl?: string;
}

export interface MetricEvidence {
  quote: string;
  anchor: string;
  subject: string;
  metric: string;
  polarity: "affirmative" | "unknown";
  condition: string;
  origin: "public_source" | "legacy";
  status: "matched" | "insufficient_evidence";
  reason: string;
  checkedAt: string;
}

export interface MetricItem {
  label: string;
  value: string;
  refIdx: number;
  evidence?: MetricEvidence;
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
  rawSha256?: string;
  anchor?: string;
}

export interface CurationInfo {
  bookmarked: boolean;
  rating: number;
  notes: string;
  tags: string[];
}

export interface RepositoryCandidate {
  url: string;
  role: "project" | "dependency" | "reference" | "comparison" | "unknown";
  status: "matched" | "insufficient" | "not_checked" | "fetch_failed";
  reason: string;
  origin?: "public_source" | "user" | "legacy";
  evidenceUrls?: string[];
  sourceUrl: string;
  quote: string;
  anchor: string;
  checkedAt: string;
}

export interface IntelligenceRecord extends ProjectEvidenceFields {
  researchCategory?: ResearchCategory;
  id: string;
  section?: ConcreteSection | null;
  outputLanguage?: OutputLanguage;
  editorialTitle?: string;
  editorialBody?: string;
  editorialOrigin?: "public_source" | "model_summary";
  region: "cn" | "global";
  regionLabel: string;
  topic: string;
  name: string;
  subtitle: string;
  summary: string;
  summaryOrigin?: "public_source" | "model_summary";
  demoUrl?: string;
  videoUrl?: string;
  award: AwardInfo;
  github: GithubTelemetry;
  repositoryCandidates?: RepositoryCandidate[];
  paper?: PaperInfo;
  metrics: MetricItem[];
  unverifiedMetrics?: MetricItem[];
  sources: SourceEvidence[];
  curation?: CurationInfo;
  createdAt?: string;
  updatedAt?: string;
}

export interface DailyArticleLink {
  label: string;
  url: string;
  domain?: string;
}

export interface DailyArticleCard extends ProjectEvidenceFields {
  researchCategory?: ResearchCategory;
  id: string;
  section: ConcreteSection | null;
  sectionLabel: string;
  region: "cn" | "global";
  regionLabel: string;
  title: string;
  primaryUrl: string;
  paragraphs: string[];
  highlights: string[];
  metricHighlightRefs?: Record<string, number>;
  sources?: SourceEvidence[];
  metrics?: MetricItem[];
  unverifiedMetrics?: MetricItem[];
  editorialOrigin?: "public_source" | "model_summary" | null;
  links: DailyArticleLink[];
  updatedBadge?: string;
  timestamp?: string;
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

export interface LiveSearchItem {
  researchCategory?: ResearchCategory;
  id: string;
  origin: "local_vault" | "live_web";
  inVaultProjectId: string;
  section: ConcreteSection | null;
  region: Exclude<RegionScope, "all">;
  sourceName: string;
  title: string;
  url: string;
  extraUrls: string[];
  snippet: string;
  highlights: string[];
  metricHighlightRefs?: Record<string, number>;
  sources?: SourceEvidence[];
  metrics?: MetricItem[];
  unverifiedMetrics?: MetricItem[];
  editorialOrigin?: "public_source" | "model_summary" | null;
  publishedAt: string;
}

export interface LiveSearchResponse {
  query: string;
  expandedQueries: string[];
  durationMs: number;
  localMatchesCount: number;
  webMatchesCount: number;
  sourcesQueried: string[];
  items: LiveSearchItem[];
}

export interface ScheduleRule {
  id: string;
  name: string;
  region: RegionScope;
  topics: string[];
  cronExpr: string;
  enabled: boolean;
  lastRunAt: string;
  lastSuccessAt?: string;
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
  autoTryModelVersions: boolean;
  deepseekBaseUrl: string;
  deepseekModel: string;
  deepseekCandidateModels: string[];
  hasDeepseekApiKey: boolean;
  deepseekApiKeyMasked: string;
  googleBaseUrl: string;
  googleModel: string;
  googleCandidateModels: string[];
  hasGoogleApiKey: boolean;
  googleApiKeyMasked: string;
  localLlmBaseUrl: string;
  localLlmModel: string;
  hasLocalLlmApiKey: boolean;
  localLlmApiKeyMasked: string;
  outboundProxy: string;
  githubLeaderboardAutoMinutes: AutoRefreshMinutes;
  githubUpdateRepo: string;
  autoUpdateCheck: boolean;
  autoUpdateDownload: boolean;
  defaultRegionScope: RegionScope;
  defaultUpdateMaxItems: number;
  outputLanguage: OutputLanguage;
  enabledSections: ConcreteSection[];
  confirmBeforeUpdate: boolean;
  auditDefaultExpanded: boolean;
  obsidianEnabled: boolean;
  obsidianVaultPath: string;
  obsidianSubfolder: string;
  llmBaseUrl: string;
  llmModel: string;
  hasLlmApiKey: boolean;
  llmApiKeyMasked: string;
  enableCnSources: boolean;
  enableGlobalSources: boolean;
  researchFeedUrls: string[] | null;
  researchFeedDefaults: string[];
  requestTimeoutSec: number;
}

export interface SettingsUpdatePayload {
  githubToken?: string;
  aiProviderMode?: AiProviderMode;
  autoTryModelVersions?: boolean;
  deepseekBaseUrl?: string;
  deepseekModel?: string;
  deepseekCandidateModels?: string[];
  deepseekApiKey?: string;
  googleBaseUrl?: string;
  googleModel?: string;
  googleCandidateModels?: string[];
  googleApiKey?: string;
  localLlmBaseUrl?: string;
  localLlmModel?: string;
  localLlmApiKey?: string;
  outboundProxy?: string;
  githubLeaderboardAutoMinutes?: AutoRefreshMinutes;
  githubUpdateRepo?: string;
  autoUpdateCheck?: boolean;
  autoUpdateDownload?: boolean;
  defaultRegionScope?: RegionScope;
  defaultUpdateMaxItems?: number;
  outputLanguage?: OutputLanguage;
  enabledSections?: ConcreteSection[];
  confirmBeforeUpdate?: boolean;
  auditDefaultExpanded?: boolean;
  obsidianEnabled?: boolean;
  obsidianVaultPath?: string;
  obsidianSubfolder?: string;
  enableCnSources?: boolean;
  enableGlobalSources?: boolean;
  researchFeedUrls?: string[] | null;
  requestTimeoutSec?: number;
}

export interface LocalModelsProbeResponse {
  online: boolean;
  baseUrl: string;
  models: string[];
  detail?: string;
}

export interface ObsidianSyncResponse {
  ok: boolean;
  vaultPath: string;
  targetDir: string;
  syncedFilesCount: number;
  indexNotePath: string;
  obsidianUri: string;
  syncedAt: string;
}

export interface ObsidianStatusResponse {
  enabled: boolean;
  vaultPath: string;
  subfolder: string;
  vaultExists: boolean;
  syncedFilesCount: number;
  lastSyncedAt: string;
  obsidianUri: string;
}

export type ReleaseChannel = "stable" | "trial";

export interface HealthStatus {
  offline?: boolean;
  buildId?: string;
  releaseChannel: ReleaseChannel;
  online: boolean;
  version: string;
  dbProjectsCount: number;
  activeSchedulesCount: number;
  llmConfigured: boolean;
  githubTokenConfigured: boolean;
}

export interface UpdaterStatus {
  releaseChannel: ReleaseChannel;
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
  watchedProjectIds?: string[];
  date: string;
  mdPath: string;
  updatedAt: string;
  projectCount: number;
  runCount: number;
  markdown: string;
  projectIds: string[];
  articles?: DailyArticleCard[];
  runs?: RunAuditSummary[];
}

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
  snapshotSha256?: string;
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
  snapshotMatch?: "exact" | "latest";
  snapshotSha256?: string;
  latestText: string;
}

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
