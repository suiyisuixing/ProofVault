import type { ContentSection, DailyArticleCard, RegionScope } from "./types/intelligence";

export const DAILY_SECTIONS = [
  { id: "all", label: "全部内容", update: "更新今日内容" },
  { id: "papers", label: "论文迭代", update: "更新论文迭代" },
  { id: "awards", label: "比赛获奖", update: "更新比赛获奖" },
  { id: "github", label: "GitHub 开源", update: "更新 GitHub 开源" }
] as const;

export const READING_REGIONS = [
  { id: "all", label: "全部" },
  { id: "cn", label: "只看国内" },
  { id: "global", label: "只看国外" }
] as const;

export function filterDailyItems<T extends Pick<DailyArticleCard, "section" | "region">>(
  items: readonly T[],
  section: ContentSection,
  viewRegion: RegionScope
): T[] {
  return items.filter(item =>
    (section === "all" || item.section === section) &&
    (viewRegion === "all" || item.region === viewRegion)
  );
}
