import type { RegionScope } from "./types/intelligence";
import type { LicenseReview, ResearchItem, ResearchStatus, ResearchVitality } from "./types/research";

export const researchStatusLabels: Record<ResearchStatus, string> = {
  confirmed: "正式获奖",
  provisional: "拟授奖公示",
  lead: "早期线索"
};

export const vitalityLabels: Record<ResearchVitality, string> = {
  recent_post_award_maintenance: "赛后近期有多周提交",
  confirmed_post_award_active: "赛后曾有开发记录",
  pre_award_only_stalled: "仅观测到赛前或获奖时活动",
  same_day_timing_unknown: "活动与获奖同日 · 先后未知",
  recent_activity_award_date_unknown: "近期有提交 · 缺获奖基准日",
  no_public_repo_found: "未找到公开仓库",
  insufficient_evidence: "证据不足 / 待人工核实"
};

const englishVitalityLabels: Record<ResearchVitality, string> = {
  recent_post_award_maintenance: "Recent post-award commits across multiple weeks",
  confirmed_post_award_active: "Recorded development after the award",
  pre_award_only_stalled: "Observed activity on or before the award time",
  same_day_timing_unknown: "Same-day activity · order unknown",
  recent_activity_award_date_unknown: "Recent commits · award date unverified",
  no_public_repo_found: "No public repository found",
  insufficient_evidence: "Insufficient evidence · manual verification required"
};

export function vitalityLabel(value?: ResearchVitality, english = false): string {
  const labels = english ? englishVitalityLabels : vitalityLabels;
  return value && labels[value] || labels.insufficient_evidence;
}

export const licenseLabels: Record<LicenseReview, string> = {
  permissive: "宽松许可",
  copyleft: "需核对互惠义务",
  restricted: "含使用限制",
  review: "需核对许可条款",
  unknown: "待核验"
};

export interface ResearchFilters {
  status: ResearchStatus | "all";
  region: RegionScope;
  capturedWithinDays: number;
  vitality: ResearchVitality | "all";
  licenseReview: LicenseReview | "all";
  minEvidence: number;
  showAllDisciplines?: boolean;
}

export const researchDefaultFilters: ResearchFilters = {
  status: "all", region: "all", capturedWithinDays: 0, vitality: "all", licenseReview: "all", minEvidence: 0
};

// The lead status covers both articles and public repository submissions.
// A repository mentioned by an article is not itself the subject of the card.
export function isResearchArticle(item: ResearchItem): boolean {
  if (item.status !== "lead" || item.projectId) return false;
  if (item.evidence.some(proof => proof.kind === "feed")) return true;
  return !item.reportedCompetitionResult && !item.repositoryLatestCommitAt &&
    !(item.track && item.evidence.some(proof => proof.kind === "repository"));
}

export function filterResearch(items: ResearchItem[], filters: ResearchFilters, now = Date.now()): ResearchItem[] {
  const since = now - filters.capturedWithinDays * 24 * 60 * 60 * 1000;
  const projectFilter = filters.vitality !== "all" || filters.licenseReview !== "all";
  return items.filter(item => (
    (filters.showAllDisciplines || item.softwareTrack !== "other") &&
    (filters.status === "all" || item.status === filters.status) &&
    (filters.region === "all" || item.region === filters.region) &&
    (!filters.capturedWithinDays || Date.parse(item.capturedAt) >= since) &&
    (!projectFilter || !isResearchArticle(item)) &&
    (filters.vitality === "all" || item.signals.vitality === filters.vitality) &&
    (filters.licenseReview === "all" || item.signals.licenseReview === filters.licenseReview) &&
    item.signals.evidenceCount >= filters.minEvidence
  )).sort((left, right) => (Date.parse(right.capturedAt) || 0) - (Date.parse(left.capturedAt) || 0));
}

export function anchorLabel(value: string): string {
  const parts = new URLSearchParams(value.replace(/^#/, ""));
  const page = parts.get("page");
  const row = parts.get("row");
  const sheet = parts.get("sheet");
  const table = parts.get("table");
  const award = parts.get("award");
  return [
    award && /^[1-9][0-9]*$/.test(award) && "第 " + award + " 条获奖记录",
    page && /^(?:[1-9][0-9]*)$/.test(page) && "第 " + page + " 页",
    sheet && sheet + " 工作表",
    table && /^(?:[1-9][0-9]*)$/.test(table) && "表 " + table,
    row && /^(?:[1-9][0-9]*)$/.test(row) && "第 " + row + " 行"
  ].filter(Boolean).join(" · ") || value;
}

export function publicResearchLink(value: string): string | undefined {
  try {
    const url = new URL(value);
    if ((url.protocol === "http:" || url.protocol === "https:") && !url.username && !url.password) return url.href;
  } catch {
    return undefined;
  }
}
