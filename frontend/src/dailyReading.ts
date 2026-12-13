import type { ContentSection, DailyArchiveDetail, DailyArticleCard, RegionScope } from "./types/intelligence";

export const DAILY_SECTIONS = [
  { id: "all", label: "全部内容", update: "更新今日内容" },
  { id: "papers", label: "论文迭代", update: "更新论文迭代" },
  { id: "awards", label: "比赛获奖", update: "更新比赛获奖" },
  { id: "github", label: "GitHub 开源", update: "更新 GitHub 开源" }
] as const;

export const READING_REGIONS = [
  { id: "all", label: "全部" },
  { id: "cn", label: "国内" },
  { id: "global", label: "海外" }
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

// Keep short summaries intact. Only the reading view abbreviates long excerpts.
export function readingPreview(paragraphs: string[]): string[] {
  if (paragraphs.join(" ").length <= 145 && paragraphs.length <= 2) return paragraphs;
  const first = Array.from(paragraphs[0]);
  // A short lead can contain just the publication date. Keep some source text in view.
  if (first.length < 60 && paragraphs.length > 1) {
    const rest = Array.from(paragraphs[1]);
    const limit = 144 - first.length;
    return [paragraphs[0], rest.length <= limit ? paragraphs[1] : trimPreview(rest, limit)];
  }
  if (first.length <= 145) return paragraphs.length === 1 ? paragraphs : [paragraphs[0]];
  return [trimPreview(first, 145)];
}

function trimPreview(text: string[], limit: number): string {
  const excerpt = text.slice(0, limit).join("");
  const end = Math.max(...["。", "！", "？", ". "].map(mark => excerpt.lastIndexOf(mark)));
  return end >= 60 ? excerpt.slice(0, end + 1) : excerpt.trimEnd() + "…";
}

// Filtered and unfiltered archives can have different last-run times on the same day.
// Match the actual articles and versions, irrespective of their presentation order.
export function matchesReading(archive: DailyArchiveDetail, visible: readonly DailyArticleCard[]): boolean {
  const expected = new Map(visible.map(card => [card.id, JSON.stringify(card)]));
  if (!expected.size || archive.projectIds.length !== expected.size ||
      new Set(archive.projectIds).size !== expected.size || archive.articles?.length !== expected.size ||
      !archive.projectIds.every(id => expected.has(id))) return false;
  for (const card of archive.articles) {
    if (expected.get(card.id) !== JSON.stringify(card)) return false;
    expected.delete(card.id);
  }
  return expected.size === 0;
}
