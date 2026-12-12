import type { LicenseReview, ResearchSignals, ResearchVitality, SoftwareTrack } from "./research";

export type TrackingState = "unread" | "review" | "watching" | "contacted" | "pass";
export type ResearchCategory = "early" | "major_org" | "resource_list" | "unreviewed";

export interface DiligenceEvidence {
  url: string;
  label: string;
  kind: string;
  sha256: string;
  mimeType: string;
  fetchedAt: string;
  httpStatus: number;
  anchor: string;
  quote: string;
}

export type ClaimVerdict = "match" | "conflict" | "insufficient" | "unchecked" | "failed";

export interface ClaimDecision {
  verdict: ClaimVerdict;
  reason: string;
  evidence: DiligenceEvidence[];
  input?: { origin: "user"; quote: string; anchor: string } | null;
  decidedAt: string;
  kind?: string;
  label?: string;
  value?: string;
}

interface SourcedLink {
  label: string;
  url: string;
  evidenceSha256: string;
}

export interface DiligencePerson {
  name: string;
  role: string;
  affiliation: string;
  profileUrl: string;
  publicLinks: SourcedLink[];
  representativeRepositories: SourcedLink[];
  evidenceSha256: string;
}

export interface DiligenceReport {
  key: string;
  query: string;
  title: string;
  kind: "repository" | "paper" | "award" | "article";
  publisher?: string;
  url: string;
  capturedAt: string;
  awardDate?: string;
  eventDate?: string;
  firstCapturedAt?: string;
  latestActivityAt?: string;
  vitality?: ResearchVitality;
  softwareTrack?: SoftwareTrack;
  description: string;
  shape: string;
  claims?: ClaimDecision[];
  awardStatus?: "confirmed" | "provisional" | "unverified" | "";
  awardTier?: string;
  awardEvent?: string;
  awardInstitution?: string;
  researchCategory?: ResearchCategory;
  investorSignals?: ResearchSignals | null;
  observedRepository?: string;
  signals: { label: string; value: string | number | boolean | null; detail: string; evidence: string[] }[];
  facts: {
    stars?: number | null;
    commits30d?: number | null;
    latestCommitAt?: string;
    latestReleaseAt?: string;
    activeWeeks90d?: number | null;
    activityObservedAt?: string;
    activityLimits?: string[];
    latestRelease?: string;
    latestReleaseKind?: "prerelease" | "release" | "";
    license?: string;
    licenseReview?: LicenseReview;
    owner?: string;
    homepage?: string;
    readmeSha256?: string;
    readmeSignals?: string[];
  };
  evidence: DiligenceEvidence[];
  team: DiligencePerson[];
  related: {
    title: string;
    url: string;
    kind: "paper" | "award" | "demo" | "repository";
    status: "verified" | "candidate";
    reason: string;
    evidenceSha256: string;
  }[];
  questions: string[];
}

export interface WorkspaceChange {
  kind: string;
  title: string;
  detail: string;
  observedAt: string;
  window: string;
  previousValue: unknown;
  currentValue: unknown;
  beforeSha256: string;
  afterSha256: string;
  priority?: number;
  textDiff?: string;
  previousObservedAt?: string;
  beforeObservedAt?: string;
  afterObservedAt?: string;
}

export interface WorkspaceEntry {
  id: string;
  title: string;
  query: string;
  watching: boolean;
  watchPaused?: boolean;
  state: TrackingState;
  notes: string;
  notesRevision?: number;
  passReasons: string[];
  intervalHours: number;
  lastCheckedAt: string;
  lastAttemptAt?: string;
  lastRefreshError?: string;
  nextCheckAt: string;
  report: DiligenceReport | null;
  changes: WorkspaceChange[];
}

export type TrackingPatch = Partial<Pick<WorkspaceEntry, "watching" | "watchPaused" | "state" | "notes" | "passReasons" | "intervalHours">>;

export interface WorkspaceWatchlist {
  items: WorkspaceEntry[];
  errors?: { id: string; detail: string }[];
}

export type BatchInput = { text: string } | { filename: string; content: string };

export interface BatchDiligence {
  id: string;
  capturedAt: string;
  inputSha256: string;
  inputFilename?: string;
  inputMimeType?: string;
  parentId?: string;
  completedAt?: string;
  reused?: boolean;
  verificationState?: string;
  status: "queued" | "running" | "done";
  processed: number;
  totalToCheck: number;
  rows: {
    title: string;
    institution: string;
    award: string;
    anchor: string;
    softwareTrack: SoftwareTrack;
    status: ResearchVitality;
    repositoryUrl: string;
    repositoryUrls?: string[];
    projectIdentity?: string;
    checkedAt?: string;
    originalText?: string;
    disposition?: "valid" | "duplicate" | "excluded";
    checkStatus?: "pending" | "complete" | "failed" | "unchecked";
    checkReason?: string;
    awaitingReview?: boolean;
    awardClaim?: ClaimDecision;
    repositoryClaims?: ClaimDecision[];
    activityClaim?: ClaimDecision;
    links?: { url: string; kind: string; disposition: string; reason: string }[];
    report?: DiligenceReport | null;
    error: string;
    projectId?: string;
    trackingState?: TrackingState | null;
  }[];
  totals: {
    total: number;
    independentProjects?: number;
    awardMatches?: number;
    awardConflicts?: number;
    awaitingReview?: number;
    unknown?: number;
    duplicate?: number;
    excluded?: number;
    valid?: number;
    failed?: number;
    software: number;
    verifiedRepositories: number;
    postAwardActive: number;
    recentMaintenance?: number;
    stalled: number;
    unresolved: number;
  };
}

export type BatchRetry = { mode: "failed" | "all" } | {
  mode: "row";
  rowIndex: number;
  softwareTrack: SoftwareTrack;
  sourceUrl?: string;
  repositoryUrl?: string;
};

export type BatchHistoryItem = Pick<BatchDiligence, "id" | "capturedAt" | "inputFilename" | "status" | "parentId">;
