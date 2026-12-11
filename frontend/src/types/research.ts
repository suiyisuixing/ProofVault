export type ResearchStatus = "confirmed" | "provisional" | "lead";
export type ResearchVitality = "confirmed_post_award_active" | "pre_award_only_stalled" |
  "recent_activity_award_date_unknown" | "no_public_repo_found" | "insufficient_evidence";
export type SoftwareTrack = "software" | "other" | "unknown";
export interface ProjectEvidenceFields {
  awardDate?: string;
  eventDate?: string;
  firstCapturedAt?: string;
  latestActivityAt?: string;
  vitality?: ResearchVitality;
  softwareTrack?: SoftwareTrack;
}
export type LicenseReview = "unknown" | "permissive" | "copyleft" | "restricted" | "review";

export interface ResearchSignals {
  stars: number | null;
  delta24h: number | null;
  delta7d: number | null;
  observation: "none" | "baseline" | "history";
  observedAt: string;
  latestCommitAt: string;
  latestActivityAt?: string;
  vitality: ResearchVitality;
  license: string;
  licenseReview: LicenseReview;
  evidenceCount: number;
  commitCount30d: number | null;
}

export interface ResearchEvidence {
  url: string;
  label: string;
  kind: "notice" | "attachment" | "feed" | "rendered" | "repository" | "demo";
  sha256: string;
  anchor: string;
  quote: string;
  mimeType: string;
  fetchedAt: string;
  httpStatus: number;
}

export interface ResearchAssociation {
  url: string;
  title: string;
  kind: "repository" | "demo";
  status: "candidate" | "verified";
  reason: string;
}

export interface ResearchItem {
  id: string;
  projectId: string;
  title: string;
  description: string;
  region: "cn" | "global";
  status: ResearchStatus;
  capturedAt: string;
  awardDate?: string;
  softwareTrack?: SoftwareTrack;
  publishedAt: string;
  publisher?: string;
  event: string;
  edition: string;
  track: string;
  tier: string;
  institution: string;
  signals: ResearchSignals;
  evidence: ResearchEvidence[];
  associations: ResearchAssociation[];
}

export interface ResearchSourceState {
  status: string;
  updatedAt: string;
  detail: string;
}

export interface ResearchResponse {
  items: ResearchItem[];
  total: number;
  sources: {
    official: ResearchSourceState;
    crawl4ai: ResearchSourceState;
    publicFeeds: ResearchSourceState;
    wechatPublic: ResearchSourceState;
    wechatExporter: ResearchSourceState;
  };
}
