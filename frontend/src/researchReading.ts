import type { RegionScope } from "./types/intelligence";
import type { LicenseReview, ResearchItem, ResearchStatus, ResearchVitality } from "./types/research";

export const researchStatusLabels: Record<ResearchStatus, string> = {
  confirmed: "正式获奖",
  provisional: "拟授奖公示",
  lead: "早期线索"
};

export const vitalityLabels: Record<ResearchVitality, string> = {
  confirmed_post_award_active: "确认赛后活跃",
  pre_award_only_stalled: "仅赛前提交 / 赛后停更",
  recent_activity_award_date_unknown: "近期有提交 · 缺获奖基准日",
  no_public_repo_found: "未找到公开仓库",
  insufficient_evidence: "证据不足 / 待人工核实"
};

export function vitalityLabel(value?: ResearchVitality): string {
  return value && vitalityLabels[value] || vitalityLabels.insufficient_evidence;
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

export function filterResearch(items: ResearchItem[], filters: ResearchFilters, now = Date.now()): ResearchItem[] {
  const since = now - filters.capturedWithinDays * 24 * 60 * 60 * 1000;
  return items.filter(item => (
    (filters.showAllDisciplines || item.softwareTrack !== "other") &&
    (filters.status === "all" || item.status === filters.status) &&
    (filters.region === "all" || item.region === filters.region) &&
    (!filters.capturedWithinDays || Date.parse(item.capturedAt) >= since) &&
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
  return [
    page && /^(?:[1-9][0-9]*)$/.test(page) && "第 " + page + " 页",
    sheet && "工作表 " + sheet,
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
