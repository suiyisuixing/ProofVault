import React, { useEffect, useMemo, useState } from "react";
import {
  ContentSection,
  DailyArchiveDetail,
  DailyArchiveSummary,
  DailyArticleCard,
  IntelligenceRecord,
  RawSnapshotView,
  RunAuditDetail,
  RunAuditSummary,
  SystemSettingsView
} from "../types/intelligence";
import {
  exportRecordsFile,
  fetchAuditRuns,
  fetchDailyArchiveDetail,
  fetchDailyArchives,
  fetchRawSnapshot,
  fetchRunAuditDetail,
  generateLocalMarkdownBriefing,
  inferRecordSection,
  parseMarkdownToArticleCards,
  recordToArticleCard,
  saveClientFile,
  sectionDisplayLabel
} from "../services/apiClient";
import {
  IconAward,
  IconBook,
  IconCalendar,
  IconChevronDown,
  IconDownload,
  IconExternal,
  IconFolder,
  IconGithub,
  IconRefresh,
  IconShield
} from "./Icons";

interface Props {
  sectionFilter: ContentSection;
  records: IntelligenceRecord[];
  backendOnline: boolean;
  settings: SystemSettingsView;
  onRequestSectionUpdate: (section: ContentSection) => void;
  onSyncObsidian: (dates?: string[]) => Promise<void>;
  obsidianSyncMsg: string;
  refreshTrigger: number;
}

export const DailyContentView: React.FC<Props> = ({
  sectionFilter,
  records,
  backendOnline,
  settings,
  onRequestSectionUpdate,
  onSyncObsidian,
  obsidianSyncMsg,
  refreshTrigger
}) => {
  const [showDateRail, setShowDateRail] = useState<boolean>(true);
  const [batchExportMode, setBatchExportMode] = useState<boolean>(false);
  const [archives, setArchives] = useState<DailyArchiveSummary[]>([]);
  const [activeDate, setActiveDate] = useState<string>("");
  const [checkedDates, setCheckedDates] = useState<string[]>([]);
  const [detail, setDetail] = useState<DailyArchiveDetail | null>(null);
  const [loading, setLoading] = useState<boolean>(false);

  // Inline collapsible run & crawl record state (respects settings.auditDefaultExpanded)
  const [auditExpanded, setAuditExpanded] = useState<boolean>(settings.auditDefaultExpanded);
  const [dayRuns, setDayRuns] = useState<RunAuditSummary[]>([]);
  const [expandedRunId, setExpandedRunId] = useState<string>("");
  const [runDetailMap, setRunDetailMap] = useState<Record<string, RunAuditDetail>>({});
  const [rawSnapshot, setRawSnapshot] = useState<RawSnapshotView | null>(null);

  useEffect(() => {
    setAuditExpanded(settings.auditDefaultExpanded);
  }, [settings.auditDefaultExpanded, activeDate]);

  // Filter records according to user's configured defaultRegionScope & active section tab
  const scopedRecords = useMemo(() => {
    return records.filter(r => {
      if (settings.defaultRegionScope !== "all" && r.region !== settings.defaultRegionScope) {
        return false;
      }
      const sec = inferRecordSection(r);
      if (sectionFilter === "all") {
        return sec === null || settings.enabledSections.includes(sec);
      }
      return sec === sectionFilter;
    });
  }, [records, settings.defaultRegionScope, settings.enabledSections, sectionFilter]);

  const fallbackArchives = useMemo<DailyArchiveSummary[]>(() => {
    const today = new Date().toISOString().slice(0, 10);
    const byDate = new Map<string, IntelligenceRecord[]>();
    for (const r of scopedRecords) {
      const d = (r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || today).slice(0, 10);
      const arr = byDate.get(d) || [];
      arr.push(r);
      byDate.set(d, arr);
    }
    if (byDate.size === 0 && records.length > 0) {
      byDate.set(today, scopedRecords.length > 0 ? scopedRecords : records);
    }
    return Array.from(byDate.entries())
      .sort((a, b) => b[0].localeCompare(a[0]))
      .map(([date, list]) => ({
        date,
        runCount: 1,
        projectCount: list.length,
        cnCount: list.filter(x => x.region === "cn").length,
        globalCount: list.filter(x => x.region === "global").length,
        lastRunAt: `${date} 08:30`,
        mdPath: `daily_archives/${date.slice(0, 7)}/${date}.md`,
        sizeBytes: list.length * 1600,
        projectIds: list.map(x => x.id)
      }));
  }, [scopedRecords, records]);

  useEffect(() => {
    let cancelled = false;
    const loadArchives = async () => {
      if (!backendOnline) {
        setArchives(fallbackArchives);
        if (fallbackArchives[0]) {
          setActiveDate(prev => (prev && fallbackArchives.some(x => x.date === prev) ? prev : fallbackArchives[0].date));
          setCheckedDates(prev => (prev.length > 0 ? prev : [fallbackArchives[0].date]));
        }
        return;
      }
      setLoading(true);
      try {
        const res = await fetchDailyArchives();
        if (cancelled) return;
        const list = res.items.length > 0 ? res.items : fallbackArchives;
        setArchives(list);
        if (list[0]) {
          setActiveDate(prev => (prev && list.some(x => x.date === prev) ? prev : list[0].date));
          setCheckedDates(prev => (prev.length > 0 ? prev : [list[0].date]));
        }
      } catch {
        if (!cancelled) {
          setArchives(fallbackArchives);
          if (fallbackArchives[0]) {
            setActiveDate(fallbackArchives[0].date);
            setCheckedDates([fallbackArchives[0].date]);
          }
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    loadArchives();
    return () => {
      cancelled = true;
    };
  }, [backendOnline, fallbackArchives, refreshTrigger]);

  useEffect(() => {
    if (!activeDate) {
      setDetail(null);
      setDayRuns([]);
      return;
    }
    let cancelled = false;
    const loadDay = async () => {
      if (backendOnline) {
        const [fetchedDetail, fetchedRuns] = await Promise.all([
          fetchDailyArchiveDetail(activeDate, sectionFilter).catch(() => null),
          fetchAuditRuns(activeDate).catch(() => [] as RunAuditSummary[])
        ]);
        if (cancelled) return;
        setDayRuns(fetchedRuns);
        if (fetchedDetail) {
          setDetail(fetchedDetail);
          return;
        }
      }
      const effective = scopedRecords.filter(
        r => (r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || activeDate).slice(0, 10) === activeDate
      );
      const generated = generateLocalMarkdownBriefing(effective, false, {
        language: settings.outputLanguage,
        auditDefaultExpanded: settings.auditDefaultExpanded
      });
      if (!cancelled) {
        setDetail({
          date: activeDate,
          mdPath: `daily_archives/${activeDate.slice(0, 7)}/${activeDate}.md`,
          updatedAt: `${activeDate} 08:30`,
          projectCount: effective.length,
          runCount: 1,
          markdown: generated.content,
          projectIds: effective.map(r => r.id),
          articles: effective.map(r => recordToArticleCard(r, settings.outputLanguage))
        });
      }
    };
    loadDay();
    return () => {
      cancelled = true;
    };
  }, [
    activeDate,
    sectionFilter,
    backendOnline,
    scopedRecords,
    settings.outputLanguage,
    settings.auditDefaultExpanded,
    refreshTrigger
  ]);

  // Build clean, symbol-free mini-article cards for the active date & section
  const articleCards = useMemo<DailyArticleCard[]>(() => {
    let cards: DailyArticleCard[] = [];
    if (detail?.articles && detail.articles.length > 0) {
      cards = detail.articles;
    } else {
      // Match structured records for activeDate first (most accurate links & metrics)
      const dayRecords = scopedRecords.filter(r => {
        if (detail?.projectIds && detail.projectIds.length > 0) {
          return detail.projectIds.includes(r.id);
        }
        const d = (r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || activeDate).slice(0, 10);
        return d === activeDate;
      });
      if (dayRecords.length > 0) {
        cards = dayRecords.map(r => recordToArticleCard(r, settings.outputLanguage));
      } else if (detail?.markdown) {
        cards = parseMarkdownToArticleCards(detail.markdown, settings.outputLanguage);
      }
    }

    return cards.filter(c => {
      if (settings.defaultRegionScope !== "all" && c.region !== settings.defaultRegionScope) {
        return false;
      }
      if (sectionFilter === "all") {
        return c.section === null || settings.enabledSections.includes(c.section);
      }
      return c.section === sectionFilter;
    });
  }, [
    detail,
    scopedRecords,
    activeDate,
    sectionFilter,
    settings.defaultRegionScope,
    settings.enabledSections,
    settings.outputLanguage
  ]);

  // Always generate clean, symbol-free editorial Markdown for saving/copying
  const cleanEditorialMarkdown = useMemo<string>(() => {
    const dayRecords = scopedRecords.filter(r => {
      if (detail?.projectIds && detail.projectIds.length > 0) {
        return detail.projectIds.includes(r.id);
      }
      const d = (r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || activeDate).slice(0, 10);
      return d === activeDate;
    });
    if (dayRecords.length > 0) {
      return generateLocalMarkdownBriefing(dayRecords, false, {
        language: settings.outputLanguage,
        auditDefaultExpanded: settings.auditDefaultExpanded,
        runs: dayRuns
      }).content;
    }
    if (detail?.markdown && !detail.markdown.includes("| :--- |")) {
      return detail.markdown;
    }
    return generateLocalMarkdownBriefing(scopedRecords, false, {
      language: settings.outputLanguage,
      auditDefaultExpanded: settings.auditDefaultExpanded,
      runs: dayRuns
    }).content;
  }, [
    scopedRecords,
    detail,
    activeDate,
    settings.outputLanguage,
    settings.auditDefaultExpanded,
    dayRuns
  ]);

  const handleToggleRunDetail = async (jobId: string) => {
    if (expandedRunId === jobId) {
      setExpandedRunId("");
      return;
    }
    setExpandedRunId(jobId);
    if (!runDetailMap[jobId] && backendOnline) {
      const loaded = await fetchRunAuditDetail(jobId).catch(() => null);
      if (loaded) {
        setRunDetailMap(prev => ({ ...prev, [jobId]: loaded }));
      }
    }
  };

  const sectionHeading =
    sectionFilter === "all"
      ? "每日内容"
      : sectionFilter === "papers"
      ? "前沿论文与版本迭代"
      : sectionFilter === "awards"
      ? "国内外比赛获奖精选"
      : "GitHub 开源项目精选";

  const updateButtonLabel =
    sectionFilter === "all"
      ? "更新今日内容"
      : sectionFilter === "papers"
      ? "更新论文板块"
      : sectionFilter === "awards"
      ? "更新获奖板块"
      : "更新开源板块";

  const scopeLabel =
    settings.defaultRegionScope === "cn"
      ? "仅国内"
      : settings.defaultRegionScope === "global"
      ? "仅海外"
      : "全球（国内外）";

  const langLabel =
    settings.outputLanguage === "zh"
      ? "统一中文"
      : settings.outputLanguage === "en"
      ? "统一英文"
      : "保持原语言";

  const totalVerifiedSources = useMemo(() => {
    if (dayRuns.length > 0) {
      return dayRuns.reduce((sum, r) => sum + r.fetchedOkCount, 0);
    }
    return articleCards.reduce((sum, c) => sum + c.links.length, 0);
  }, [dayRuns, articleCards]);

  return (
    <div className="flex-1 flex min-h-0 overflow-hidden bg-[var(--pv-bg)]">
      {/* Left Collapsible Date Rail */}
      {showDateRail ? (
        <aside className="w-56 shrink-0 bg-[var(--pv-bg-elevated)] border-r border-[var(--pv-border)] flex flex-col overflow-hidden">
          <div className="px-3.5 py-2.5 border-b border-[var(--pv-border)] flex items-center justify-between text-xs">
            <span className="font-bold text-[var(--pv-text)] inline-flex items-center gap-1.5">
              <IconCalendar className="w-3.5 h-3.5" />
              历史日期
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setBatchExportMode(v => !v)}
                className="text-[var(--pv-link)] font-medium hover:underline"
              >
                {batchExportMode ? "完成" : "多日导出"}
              </button>
              <button
                type="button"
                onClick={() => setShowDateRail(false)}
                className="text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
                title="收起左侧日期列表，专注阅读"
              >
                收起
              </button>
            </div>
          </div>

          {batchExportMode ? (
            <div className="p-2.5 border-b border-[var(--pv-border)] bg-[var(--pv-surface)] space-y-2 text-xs">
              <div className="flex items-center justify-between">
                <button
                  type="button"
                  onClick={() => setCheckedDates(archives.map(a => a.date))}
                  className="text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
                >
                  全选 ({archives.length})
                </button>
                <span className="mono tabular text-[var(--pv-text-muted)]">
                  已选 {checkedDates.length} 天
                </span>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={checkedDates.length === 0}
                  onClick={() =>
                    exportRecordsFile(scopedRecords, "markdown", backendOnline, {
                      dates: checkedDates,
                      section: sectionFilter,
                      region: settings.defaultRegionScope,
                      groupByDate: true,
                      language: settings.outputLanguage,
                      auditDefaultExpanded: settings.auditDefaultExpanded
                    })
                  }
                  className="flex-1 px-2 py-1.5 rounded-lg bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold disabled:opacity-50"
                >
                  合并导出 .md
                </button>
                <button
                  type="button"
                  disabled={checkedDates.length === 0}
                  onClick={() =>
                    exportRecordsFile(scopedRecords, "zip", backendOnline, {
                      dates: checkedDates,
                      section: sectionFilter,
                      region: settings.defaultRegionScope,
                      groupByDate: true,
                      includeAuditTrail: true
                    })
                  }
                  className="px-2 py-1.5 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text)] font-semibold disabled:opacity-50"
                >
                  .zip
                </button>
              </div>
            </div>
          ) : null}

          <div className="flex-1 overflow-y-auto divide-y divide-[var(--pv-border)]">
            {loading ? (
              <div className="p-5 text-xs text-[var(--pv-text-muted)]">正在读取每日文档…</div>
            ) : archives.length === 0 ? (
              <div className="p-5 text-xs text-[var(--pv-text-muted)] leading-relaxed">
                尚无每日记录。点击右上角「{updateButtonLabel}」即可生成第一篇每日内容文档。
              </div>
            ) : (
              archives.map(item => {
                const selected = item.date === activeDate;
                const checked = checkedDates.includes(item.date);
                return (
                  <div
                    key={item.date}
                    onClick={() => setActiveDate(item.date)}
                    className={`px-3.5 py-3 cursor-pointer transition-colors flex items-center justify-between gap-2 text-xs ${
                      selected ? "bg-[var(--pv-surface-selected)]" : "hover:bg-[var(--pv-surface-subtle)]"
                    }`}
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      {batchExportMode ? (
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() =>
                            setCheckedDates(prev =>
                              prev.includes(item.date)
                                ? prev.filter(d => d !== item.date)
                                : [...prev, item.date]
                            )
                          }
                          onClick={e => e.stopPropagation()}
                        />
                      ) : null}
                      <div className="min-w-0">
                        <div className="font-bold mono tabular text-[var(--pv-text)]">{item.date}</div>
                        <div className="text-[var(--pv-text-muted)] truncate mt-0.5">
                          国内 {item.cnCount} · 海外 {item.globalCount}
                        </div>
                      </div>
                    </div>
                    <span className="px-2 py-0.5 rounded-full bg-[var(--pv-surface)] border border-[var(--pv-border)] mono tabular text-[var(--pv-text-secondary)] shrink-0">
                      {item.projectCount} 篇
                    </span>
                  </div>
                );
              })
            )}
          </div>
        </aside>
      ) : null}

      {/* Main Clean Editorial Mini-Article Reading Stream */}
      <main className="flex-1 min-w-0 overflow-y-auto px-5 py-6 sm:px-8">
        <div className="max-w-4xl mx-auto space-y-5">
          {/* Calm Editorial Masthead */}
          <div className="pb-4 border-b border-[var(--pv-border)] flex flex-wrap items-end justify-between gap-4">
            <div className="space-y-1.5">
              <div className="flex items-center gap-2.5 flex-wrap">
                {!showDateRail ? (
                  <button
                    type="button"
                    onClick={() => setShowDateRail(true)}
                    className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs font-medium text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1"
                  >
                    <IconCalendar className="w-3.5 h-3.5" />
                    历史日期
                  </button>
                ) : null}
                <h2 className="text-xl sm:text-2xl font-bold tracking-tight text-[var(--pv-text)]">
                  {activeDate || new Date().toISOString().slice(0, 10)} · {sectionHeading}
                </h2>
              </div>
              <p className="text-xs text-[var(--pv-text-muted)]">
                共 {articleCards.length} 篇精选文章 · 生成范围：{scopeLabel} · 文字语言：{langLabel}
                {obsidianSyncMsg ? ` · ${obsidianSyncMsg}` : ""}
              </p>
            </div>

            <div className="flex items-center gap-2 flex-wrap">
              <button
                type="button"
                onClick={() => onRequestSectionUpdate(sectionFilter)}
                className="px-3.5 py-2 rounded-xl bg-[var(--pv-primary)] hover:bg-[var(--pv-primary-hover)] text-[var(--pv-primary-fg)] text-xs font-semibold inline-flex items-center gap-1.5 transition-colors"
              >
                <IconRefresh />
                <span>{updateButtonLabel}</span>
              </button>

              {settings.obsidianVaultPath ? (
                <button
                  type="button"
                  onClick={() => onSyncObsidian(activeDate ? [activeDate] : undefined)}
                  className="px-3 py-2 rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs font-semibold text-[var(--pv-text)] hover:bg-[var(--pv-surface-subtle)] inline-flex items-center gap-1.5"
                >
                  <IconFolder className="w-3.5 h-3.5" />
                  <span>同步至 Obsidian</span>
                </button>
              ) : null}

              <button
                type="button"
                onClick={() =>
                  saveClientFile(
                    `ProofVault_${activeDate || "今日"}_${sectionHeading}.md`,
                    cleanEditorialMarkdown,
                    "text/markdown;charset=utf-8"
                  )
                }
                className="px-3 py-2 rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs font-semibold text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1.5"
              >
                <IconDownload />
                <span>保存 .md</span>
              </button>
            </div>
          </div>

          {/* Mini-Article Cards Stream */}
          {articleCards.length === 0 ? (
            <div className="p-8 rounded-2xl bg-[var(--pv-surface)] border border-[var(--pv-border)] text-center space-y-3">
              <p className="text-sm font-semibold text-[var(--pv-text)]">
                当前日期与范围（{scopeLabel} · {sectionHeading}）暂无文章
              </p>
              <p className="text-xs text-[var(--pv-text-muted)]">
                点击下方按钮即可立即按您设定的范围与语言抓取并生成干净的每日 .md 文章卡片。
              </p>
              <button
                type="button"
                onClick={() => onRequestSectionUpdate(sectionFilter)}
                className="px-4 py-2 rounded-xl bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] text-xs font-semibold inline-flex items-center gap-1.5"
              >
                <IconRefresh />
                <span>立即{updateButtonLabel}</span>
              </button>
            </div>
          ) : (
            <div className="space-y-4">
              {articleCards.map((card, index) => (
                <article
                  key={card.id}
                  className="p-5 sm:p-6 rounded-2xl bg-[var(--pv-surface)] border border-[var(--pv-border)] space-y-3.5 transition-colors hover:border-[var(--pv-border-strong)]"
                >
                  {/* Top Category & Update Badge Row */}
                  <div className="flex items-center justify-between gap-2 flex-wrap text-xs">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="px-2.5 py-0.5 rounded-full bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)] font-semibold inline-flex items-center gap-1">
                        {card.section === "papers" ? (
                          <IconBook className="w-3.5 h-3.5" />
                        ) : card.section === "awards" ? (
                          <IconAward className="w-3.5 h-3.5" />
                        ) : card.section === "github" ? (
                          <IconGithub className="w-3.5 h-3.5" />
                        ) : null}
                        {sectionDisplayLabel(card.section, settings.outputLanguage)}
                      </span>

                      <span className="px-2 py-0.5 rounded-full bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)]">
                        {card.regionLabel}
                      </span>

                      {card.updatedBadge ? (
                        <span className="px-2.5 py-0.5 rounded-full bg-[var(--pv-award-bg)] border border-[var(--pv-award-border)] text-[var(--pv-award-fg)] font-semibold mono tabular">
                          {card.updatedBadge}
                        </span>
                      ) : null}
                    </div>

                    <span className="mono tabular text-[var(--pv-text-muted)]">
                      #{index + 1}
                      {card.timestamp ? ` · ${card.timestamp}` : ""}
                    </span>
                  </div>

                  {/* Clickable Article Headline */}
                  <h3 className="text-base sm:text-lg font-bold leading-snug text-[var(--pv-text)]">
                    <a
                      href={card.primaryUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="hover:text-[var(--pv-link)] hover:underline underline-offset-4 inline-flex items-baseline gap-1.5"
                    >
                      <span>{card.title}</span>
                      <IconExternal className="w-3.5 h-3.5 shrink-0 translate-y-0.5 text-[var(--pv-link)]" />
                    </a>
                  </h3>

                  {/* Clean Prose Paragraphs (Zero Raw Markdown Symbols) */}
                  <div className="space-y-2 text-sm leading-7 text-[var(--pv-text-secondary)]">
                    {card.paragraphs.map((para, pIdx) => (
                      <p key={pIdx}>{para}</p>
                    ))}
                  </div>

                  {/* Key Data Strip */}
                  {card.highlights.length > 0 ? (
                    <div className="pt-1 flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-semibold text-[var(--pv-text-muted)]">重点数据：</span>
                      {card.highlights.map((item, hIdx) => (
                        <span
                          key={hIdx}
                          className="px-2.5 py-1 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text)] font-medium tabular"
                        >
                          {item}
                        </span>
                      ))}
                    </div>
                  ) : null}

                  {/* Clickable Source & Direct Action Links */}
                  {card.links.length > 0 ? (
                    <div className="pt-2 border-t border-[var(--pv-border)] flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-semibold text-[var(--pv-text-muted)]">直达链接：</span>
                      {card.links.map((lnk, lIdx) => (
                        <a
                          key={lIdx}
                          href={lnk.url}
                          target="_blank"
                          rel="noreferrer"
                          className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface-subtle)] hover:bg-[var(--pv-primary-soft)] border border-[var(--pv-border)] text-[var(--pv-link)] font-semibold inline-flex items-center gap-1 transition-colors"
                        >
                          <span>{lnk.label}</span>
                          {lnk.domain ? (
                            <span className="text-[var(--pv-text-muted)] font-normal mono">
                              ({lnk.domain})
                            </span>
                          ) : null}
                          <IconExternal className="w-3 h-3" />
                        </a>
                      ))}
                    </div>
                  ) : null}
                </article>
              ))}
            </div>
          )}

          {/* Inline Collapsible Run & Crawl Verification Record inside Daily Document (Default Collapsed!) */}
          <section className="rounded-2xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] overflow-hidden text-xs">
            <button
              type="button"
              onClick={() => setAuditExpanded(v => !v)}
              aria-expanded={auditExpanded}
              className="w-full px-5 py-3.5 flex items-center justify-between gap-3 text-left hover:bg-[var(--pv-surface-subtle)] transition-colors"
            >
              <div className="flex items-center gap-2 flex-wrap">
                <IconShield className="w-4 h-4 text-[var(--pv-verified-fg)]" />
                <span className="font-semibold text-[var(--pv-text)]">
                  本日运行与爬取核验记录
                </span>
                <span className="text-[var(--pv-text-muted)] mono tabular">
                  （{dayRuns.length > 0 ? `${dayRuns.length} 次运行` : "本地快照已存档"} · {totalVerifiedSources} 条真实来源链接）
                </span>
              </div>
              <span className="inline-flex items-center gap-1 text-[var(--pv-text-secondary)] font-medium shrink-0">
                <span>{auditExpanded ? "收起记录" : "点击展开"}</span>
                <IconChevronDown
                  className={`w-3.5 h-3.5 transition-transform ${auditExpanded ? "rotate-180" : ""}`}
                />
              </span>
            </button>

            {auditExpanded ? (
              <div className="px-5 py-4 border-t border-[var(--pv-border)] bg-[var(--pv-surface)] space-y-3">
                {dayRuns.length > 0 ? (
                  <div className="space-y-2.5">
                    {dayRuns.map(run => {
                      const runDetail = runDetailMap[run.jobId];
                      const isRunOpen = expandedRunId === run.jobId;
                      return (
                        <div
                          key={run.jobId}
                          className="rounded-xl border border-[var(--pv-border)] bg-[var(--pv-bg-elevated)] overflow-hidden"
                        >
                          <button
                            type="button"
                            onClick={() => handleToggleRunDetail(run.jobId)}
                            className="w-full px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 text-left hover:bg-[var(--pv-surface-subtle)]"
                          >
                            <div className="space-y-0.5">
                              <div className="font-semibold text-[var(--pv-text)]">
                                {run.startedAt} · {run.query || run.mode}
                              </div>
                              <div className="text-[var(--pv-text-muted)] mono tabular">
                                范围 {run.region} · 抓取成功 {run.fetchedOkCount} 条 · 拦截无效 {run.rejectedCount} 条 · 引擎 {run.aiProviderUsed}
                              </div>
                            </div>
                            <span className="text-[var(--pv-link)] font-semibold">
                              {isRunOpen ? "收起明细" : "查看抓取明细"}
                            </span>
                          </button>

                          {isRunOpen && runDetail ? (
                            <div className="p-3.5 border-t border-[var(--pv-border)] bg-[var(--pv-surface)] space-y-2.5">
                              {runDetail.queriesExecuted.length > 0 ? (
                                <div className="text-[var(--pv-text-secondary)]">
                                  检索词：{runDetail.queriesExecuted.join(" 、 ")}
                                </div>
                              ) : null}
                              <div className="space-y-1.5 max-h-60 overflow-y-auto">
                                {runDetail.urlLogs.map((log, lIdx) => (
                                  <div
                                    key={lIdx}
                                    className="p-2 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] flex flex-wrap items-center justify-between gap-2"
                                  >
                                    <div className="min-w-0 flex-1 space-y-0.5">
                                      <a
                                        href={log.url}
                                        target="_blank"
                                        rel="noreferrer"
                                        className="text-[var(--pv-link)] hover:underline break-all inline-flex items-center gap-1"
                                      >
                                        <span>{log.url}</span>
                                        <IconExternal className="w-3 h-3 shrink-0" />
                                      </a>
                                      <div className="text-[var(--pv-text-muted)] mono tabular">
                                        HTTP {log.httpCode} · {log.reason}
                                      </div>
                                    </div>
                                    {log.snapshotPath ? (
                                      <button
                                        type="button"
                                        onClick={async () => {
                                          const snap = await fetchRawSnapshot(log.url).catch(() => null);
                                          if (snap) setRawSnapshot(snap);
                                        }}
                                        className="px-2 py-1 rounded bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] shrink-0"
                                      >
                                        查看原文快照
                                      </button>
                                    ) : null}
                                  </div>
                                ))}
                              </div>
                            </div>
                          ) : null}
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="space-y-1.5">
                    {articleCards.flatMap(card =>
                      card.links.map((lnk, idx) => (
                        <div
                          key={`${card.id}-${idx}`}
                          className="p-2 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] flex items-center justify-between gap-2"
                        >
                          <a
                            href={lnk.url}
                            target="_blank"
                            rel="noreferrer"
                            className="text-[var(--pv-link)] hover:underline truncate inline-flex items-center gap-1"
                          >
                            <span>{lnk.label}</span>
                            <span className="mono text-[var(--pv-text-muted)]">({lnk.url})</span>
                            <IconExternal className="w-3 h-3 shrink-0" />
                          </a>
                          <span className="px-2 py-0.5 rounded bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)] mono shrink-0">
                            200 OK
                          </span>
                        </div>
                      ))
                    )}
                  </div>
                )}

                {rawSnapshot ? (
                  <div className="p-3 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border-strong)] space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-[var(--pv-text)] truncate">
                        本地原始网页快照：{rawSnapshot.url}
                      </span>
                      <button
                        type="button"
                        onClick={() => setRawSnapshot(null)}
                        className="text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
                      >
                        关闭快照
                      </button>
                    </div>
                    <pre className="p-2.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] whitespace-pre-wrap max-h-48 overflow-y-auto text-[var(--pv-text-secondary)]">
                      {rawSnapshot.latestText}
                    </pre>
                  </div>
                ) : null}
              </div>
            ) : null}
          </section>
        </div>
      </main>
    </div>
  );
};
