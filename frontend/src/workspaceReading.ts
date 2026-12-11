import type { ResearchCategory, TrackingState, WorkspaceChange, WorkspaceEntry } from "./types/workspace";

export const trackingLabels: Record<TrackingState, string> = {
  unread: "未读线索",
  review: "待深看",
  watching: "持续盯盘",
  contacted: "已触达团队",
  pass: "Pass"
};

export const categoryLabels: Record<Exclude<ResearchCategory, "unreviewed">, string> = {
  early: "独立团队／高校线索",
  major_org: "成熟机构官方仓",
  resource_list: "资料集合"
};

export function applyEarlyResearch<T extends { researchCategory?: ResearchCategory }>(items: T[], enabled: boolean): T[] {
  return enabled ? items.filter(item => item.researchCategory === "early") : items;
}

export function compareValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "暂无可比观测";
  if (typeof value === "number" || typeof value === "boolean" || typeof value === "string") return String(value);
  if (Array.isArray(value)) return value.length ? value.map(compareValue).join("\n") : "无";
  return JSON.stringify(value, null, 2) || "暂无可比观测";
}

export function latestChanges(entry: WorkspaceEntry): WorkspaceChange[] {
  return [...entry.changes].sort((a, b) =>
    (Date.parse(b.observedAt) || 0) - (Date.parse(a.observedAt) || 0) || (b.priority ?? 0) - (a.priority ?? 0));
}

export function orderWatchlist(items: WorkspaceEntry[]): WorkspaceEntry[] {
  const ranked = items.map(entry => {
    const newest = latestChanges(entry)[0];
    return {
      entry, newest,
      stamp: Date.parse(newest?.observedAt || entry.lastCheckedAt || "") || 0
    };
  });
  return ranked.sort((a, b) => Number(Boolean(b.newest)) - Number(Boolean(a.newest)) ||
    b.stamp - a.stamp || (b.newest?.priority ?? 0) - (a.newest?.priority ?? 0)).map(row => row.entry);
}

export function initialSettingsTab(search: string): "models" | null {
  return new URLSearchParams(search).get("settings") === "api" ? "models" : null;
}
