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
  state: TrackingState;
  notes: string;
  passReasons: string[];
  intervalHours: number;
  lastCheckedAt: string;
  nextCheckAt: string;
  report: DiligenceReport | null;
  changes: WorkspaceChange[];
}

export type TrackingPatch = Partial<Pick<WorkspaceEntry, "watching" | "state" | "notes" | "passReasons" | "intervalHours">>;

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
    report?: DiligenceReport | null;
    error: string;
  }[];
  totals: {
    total: number;
    software: number;
    verifiedRepositories: number;
    postAwardActive: number;
    stalled: number;
    unresolved: number;
  };
}
