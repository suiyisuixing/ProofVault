import React, { useEffect, useMemo, useState } from "react";
import {
  ContentSection,
  DailyArchiveDetail,
  DailyArchiveSummary,
  IntelligenceRecord,
  RawSnapshotView,
  RegionScope,
  RunAuditDetail,
  RunAuditSummary,
  SystemSettingsView
} from "../types/intelligence";
import {
  exportRecordsFile,
  localCalendarDay,
  fetchDailyArchiveDetail,
  fetchDailyArchives,
  fetchRawSnapshot,
  runSnapshotLabel,
  fetchRunAuditDetail,
  generateLocalMarkdownBriefing,
  inferRecordSection,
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
  IconGlobe,
  IconGithub,
  IconRefresh,
  IconSearch,
  IconShield
} from "./Icons";
import { DAILY_SECTIONS, filterDailyItems, READING_REGIONS } from "../dailyReading";
import { applyEarlyResearch } from "../workspaceReading";
import { EarlyResearchToggle } from "./EarlyResearchToggle";
import { DisciplineToggle, ProjectEvidenceDates, ProjectVitality } from "./ProjectEvidenceDates";

interface Props {
  viewRegion: RegionScope;
  onViewRegionChange: (region: RegionScope) => void;
  sectionFilter: ContentSection;
  onSectionChange: (section: ContentSection) => void;
  records: IntelligenceRecord[];
  backendOnline: boolean;
  settings: SystemSettingsView;
  collecting: boolean;
  onRequestSectionUpdate: (section: ContentSection) => void;
  onQuickSearch: (query: string) => void;
  onOpenGenerationSettings: () => void;
  showAllDisciplines?: boolean;
  onShowAllDisciplines?: (enabled: boolean) => void;
  refreshTrigger: number;
  earlyResearch: boolean;
  onEarlyResearchChange: (enabled: boolean) => void;
  onDiligence: (target: { id?: string; query?: string }) => void;
}

export const DailyContentView: React.FC<Props> = ({
  sectionFilter,
  onSectionChange,
  viewRegion,
  onViewRegionChange,
  records,
  backendOnline,
  settings,
  collecting,
  onRequestSectionUpdate,
  onQuickSearch,
  onOpenGenerationSettings,
  showAllDisciplines,
  onShowAllDisciplines,
  refreshTrigger,
  earlyResearch,
  onEarlyResearchChange,
  onDiligence
}) => {
  const [quickQuery, setQuickQuery] = useState("");
  const [showDateRail, setShowDateRail] = useState<boolean>(true);
  const [batchExportMode, setBatchExportMode] = useState<boolean>(false);
  const [archives, setArchives] = useState<DailyArchiveSummary[]>([]);
  const [activeDate, setActiveDate] = useState<string>("");
  const [checkedDates, setCheckedDates] = useState<string[]>([]);
  const [readError, setReadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [detail, setDetail] = useState<DailyArchiveDetail | null>(null);
  const [loading, setLoading] = useState<boolean>(false);

  // Inline collapsible run & crawl record state (respects settings.auditDefaultExpanded)
  const [auditExpanded, setAuditExpanded] = useState<boolean>(settings.auditDefaultExpanded);
  const [dayRuns, setDayRuns] = useState<RunAuditSummary[]>([]);
  const [expandedRunId, setExpandedRunId] = useState<string>("");
  const [runDetailMap, setRunDetailMap] = useState<Record<string, RunAuditDetail>>({});
  const [snapshotResult, setRawSnapshot] = useState<(RawSnapshotView & { jobId: string }) | null>(null);
  const rawSnapshot = snapshotResult?.jobId === expandedRunId ? snapshotResult : null;

  useEffect(() => {
    setAuditExpanded(settings.auditDefaultExpanded);
  }, [settings.auditDefaultExpanded, activeDate]);

  const fallbackArchives = useMemo<DailyArchiveSummary[]>(() => {
    const today = localCalendarDay();
    const byDate = new Map<string, IntelligenceRecord[]>();
    for (const r of records) {
      const d = localCalendarDay(r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || today);
      const arr = byDate.get(d) || [];
      arr.push(r);
      byDate.set(d, arr);
    }
    return Array.from(byDate.entries())
      .sort((a, b) => b[0].localeCompare(a[0]))
      .map(([date, list]) => ({
        date,
        runCount: 0,
        projectCount: list.length,
        cnCount: list.filter(x => x.region === "cn").length,
        globalCount: list.filter(x => x.region === "global").length,
        lastRunAt: "",
        mdPath: `daily_archives/${date.slice(0, 7)}/${date}.md`,
        sizeBytes: 0,
        projectIds: list.map(x => x.id)
      }));
  }, [records]);

  useEffect(() => {
    let cancelled = false;
    const updateList = (list: DailyArchiveSummary[]) => {
      setArchives(list);
      const dates = list.map(item => item.date);
      setActiveDate(prev => dates.includes(prev) ? prev : dates[0] ?? "");
      setCheckedDates(prev => prev.filter(date => dates.includes(date)));
    };
    setLoading(true);
    setReadError("");
    const load = backendOnline
      ? fetchDailyArchives().then(result => result.items)
      : Promise.resolve(fallbackArchives);
    load.then(list => {
      if (!cancelled) updateList(list);
    }).catch(() => {
      if (!cancelled) {
        updateList([]);
        setReadError("每日归档列表读取失败，请刷新本地引擎后重试。");
      }
    }).finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [backendOnline, fallbackArchives, refreshTrigger]);

  useEffect(() => {
    let cancelled = false;
    setDetail(null);
    setDayRuns([]);
    setExpandedRunId("");
    setRunDetailMap({});
    setRawSnapshot(null);
    setActionError("");
    if (!activeDate) return;
    if (backendOnline) {
      fetchDailyArchiveDetail(activeDate)
        .then(day => {
          if (cancelled) return;
          setDetail(day);
          setDayRuns(day.runs ?? []);
        })
        .catch(() => { if (!cancelled) setActionError("当日归档读取失败，请刷新后重试。"); });
    } else {
      const list = records.filter(r =>
        localCalendarDay(r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt) === activeDate
      );
      setDetail({
        date: activeDate, mdPath: "", updatedAt: "", runCount: 0, projectCount: list.length,
        projectIds: list.map(r => r.id),
        articles: list.map(r => recordToArticleCard(r, settings.outputLanguage)),
        markdown: ""
      });
    }
    return () => { cancelled = true; };
  }, [activeDate, backendOnline, records, settings.outputLanguage, settings.auditDefaultExpanded, refreshTrigger]);

  const dayCards = applyEarlyResearch(detail?.date === activeDate ? (detail.articles ?? []) : [], earlyResearch)
    .filter(card => showAllDisciplines || card.softwareTrack !== "other");
  const articleCards = filterDailyItems(dayCards, sectionFilter, viewRegion);
  const exportDates = async (format: "zip" | "markdown", dates: string[]) => {
    setActionError("");
    try {
      const exportRecords = backendOnline
        ? []
        : applyEarlyResearch(records, earlyResearch).filter(record =>
            (viewRegion === "all" || record.region === viewRegion) &&
            (sectionFilter === "all" || inferRecordSection(record) === sectionFilter)
          );
      await exportRecordsFile(exportRecords, format, backendOnline, {
        dates, section: sectionFilter, region: viewRegion, groupByDate: true, includeAuditTrail: format === "zip",
        language: settings.outputLanguage, auditDefaultExpanded: settings.auditDefaultExpanded, earlyResearch
      });
    } catch (error) {
      setActionError(`导出失败：${error instanceof Error ? error.message : "请重试"}`);
    }
  };

  const saveDay = async () => {
    setActionError("");
    try {
      let markdown;
      if (backendOnline) {
        const archive = sectionFilter === "all" && viewRegion === "all" && !earlyResearch
          ? detail : await fetchDailyArchiveDetail(activeDate, sectionFilter, viewRegion, undefined, earlyResearch);
        markdown = archive?.markdown;
      } else {
        const visibleIds = new Set(articleCards.map(card => card.id));
        const samples = records.filter(record => visibleIds.has(record.id));
        markdown = "# 演示样本预览\n\n" + generateLocalMarkdownBriefing(samples, false, {
          date: activeDate, language: settings.outputLanguage, auditDefaultExpanded: settings.auditDefaultExpanded
        }).content;
      }
      if (!markdown) throw new Error("所选日期与阅读范围暂无可导出的内容。");
      saveClientFile(`ProofVault_${activeDate}_${sectionHeading}.md`, markdown, "text/markdown;charset=utf-8");
    } catch (error) {
      setActionError(`导出失败：${error instanceof Error ? error.message : "请重试"}`);
    }
  };

  const handleToggleRunDetail = async (jobId: string) => {
    setRawSnapshot(null);
    if (expandedRunId === jobId) {
      setExpandedRunId("");
      return;
    }
    setExpandedRunId(jobId);
    if (!runDetailMap[jobId] && backendOnline) {
      const loaded = await fetchRunAuditDetail(jobId).catch(() => null);
      if (!loaded) setActionError("运行明细读取失败。");
      if (loaded) {
        setRunDetailMap(prev => ({ ...prev, [jobId]: loaded }));
      }
    }
  };

  const selectedSection = DAILY_SECTIONS.find(section => section.id === sectionFilter) ?? DAILY_SECTIONS[0];
  const sectionHeading = sectionFilter === "all" ? "每日内容" : selectedSection.label;
  const updateButtonLabel = selectedSection.update;

  const scopeLabel =
    settings.defaultRegionScope === "cn"
      ? "仅国内"
      : settings.defaultRegionScope === "global"
      ? "仅国外"
      : "全球（国内外）";

  const langLabel =
    settings.outputLanguage === "zh"
      ? "统一中文"
      : settings.outputLanguage === "en"
      ? "统一英文"
      : "保持原语言";

  const sourceCount = new Set(articleCards.flatMap(card => card.links.map(link => link.url))).size;

  return (
    <div className="flex-1 flex flex-col md:flex-row min-h-0 overflow-hidden bg-[var(--pv-bg)]">
      {/* Left Collapsible Date Rail */}
      {showDateRail ? (
        <aside className="w-full md:w-52 max-h-44 md:max-h-none shrink-0 bg-[var(--pv-bg-elevated)] border-b md:border-b-0 md:border-r border-[var(--pv-border)] flex flex-col overflow-hidden">
          <div className="px-3.5 py-2.5 border-b border-[var(--pv-border)] flex items-center justify-between text-xs">
            <span className="font-bold text-[var(--pv-text)] inline-flex items-center gap-1.5">
              <IconCalendar className="w-3.5 h-3.5" />
              历史日期
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  if (!batchExportMode && !checkedDates.length && activeDate) setCheckedDates([activeDate]);
                  setBatchExportMode(v => !v);
                }}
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
                  onClick={() => exportDates("markdown", checkedDates)}
                  className="flex-1 px-2 py-1.5 rounded-lg bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold disabled:opacity-50"
                >
                  合并导出 .md
                </button>
                <button
                  type="button"
                  disabled={!backendOnline || checkedDates.length === 0}
                  title={backendOnline ? "按日期导出 ZIP" : "ZIP 导出需要连接本地引擎"}
                  onClick={() => exportDates("zip", checkedDates)}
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
                暂无历史归档。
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
                  {activeDate || localCalendarDay()} · {sectionHeading}
                </h2>
              </div>
              <p className="text-xs text-[var(--pv-text-muted)]">共 {articleCards.length} 篇</p>
            </div>

            <form
              className="flex items-center gap-2 w-full sm:w-auto text-xs"
              role="search"
              aria-label="快捷全网搜索"
              onSubmit={e => {
                e.preventDefault();
                if (quickQuery.trim()) onQuickSearch(quickQuery.trim());
              }}
            >
              <input
                type="search"
                aria-label="快捷全网搜索"
                value={quickQuery}
                maxLength={120}
                onChange={e => setQuickQuery(e.target.value)}
                placeholder="搜索论文、项目、赛事"
                className="min-w-0 flex-1 sm:w-44 px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)]"
              />
              <button
                type="submit"
                disabled={!quickQuery.trim()}
                className="px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-link)] font-semibold inline-flex items-center gap-1 disabled:opacity-50"
              >
                <IconSearch className="w-3.5 h-3.5" /> 全网快搜
              </button>
            </form>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 text-xs">
            <div role="group" aria-label="每日内容分类" className="flex flex-wrap gap-1.5">
              {DAILY_SECTIONS.map(section => (
                <button
                  key={section.id}
                  type="button"
                  aria-pressed={sectionFilter === section.id}
                  onClick={() => onSectionChange(section.id)}
                  className={`px-2.5 py-1.5 rounded-full border whitespace-nowrap ${
                    sectionFilter === section.id
                      ? "border-[var(--pv-primary)] bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)] font-semibold"
                      : "border-[var(--pv-border)] bg-[var(--pv-surface)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
                  }`}
                >
                  {section.label} <span className="tabular">{filterDailyItems(dayCards, section.id, viewRegion).length}</span>
                </button>
              ))}
              <EarlyResearchToggle enabled={earlyResearch} onChange={onEarlyResearchChange} />
            </div>
            <div role="group" aria-label="阅读范围" className="inline-flex flex-wrap gap-0.5 p-0.5 rounded-xl border border-[var(--pv-border)] bg-[var(--pv-bg-elevated)]">
              {READING_REGIONS.map(region => (
                <button
                  key={region.id}
                  type="button"
                  aria-pressed={viewRegion === region.id}
                  onClick={() => onViewRegionChange(region.id)}
                  className={`px-2 py-1.5 rounded-lg whitespace-nowrap ${
                    viewRegion === region.id
                      ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold"
                      : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface)]"
                  }`}
                >
                  {region.label} <span className="tabular">({filterDailyItems(dayCards, sectionFilter, region.id).length})</span>
                </button>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={onOpenGenerationSettings}
                title="修改下次生成的范围与语言"
                className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1.5"
              >
                <IconGlobe className="w-3.5 h-3.5" />
                下次生成：{scopeLabel} · {langLabel}
              </button>
              {onShowAllDisciplines && <DisciplineToggle enabled={Boolean(showAllDisciplines)} onChange={onShowAllDisciplines} />}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={!activeDate || articleCards.length === 0}
                onClick={() => void saveDay()}
                className="px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] font-semibold text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1.5 disabled:opacity-50"
              >
                <IconDownload />
                保存 .md
              </button>
              <button
                type="button"
                disabled={collecting || !backendOnline}
                onClick={() => onRequestSectionUpdate(sectionFilter)}
                className="px-3.5 py-2 rounded-lg bg-[var(--pv-primary)] hover:bg-[var(--pv-primary-hover)] text-[var(--pv-primary-fg)] font-semibold inline-flex items-center gap-1.5 disabled:opacity-60"
              >
                <IconRefresh />
                {collecting ? "采集中…" : updateButtonLabel}
              </button>
            </div>
          </div>

          {(readError || actionError) && <p role="alert" className="text-sm text-[var(--pv-danger-fg)]">{readError || actionError}</p>}
          {/* Mini-Article Cards Stream */}
          {articleCards.length === 0 ? (
            <div className="p-8 rounded-2xl bg-[var(--pv-surface)] border border-[var(--pv-border)] text-center">
              <p className="text-sm text-[var(--pv-text-secondary)]">
                {loading || (activeDate && detail?.date !== activeDate && !actionError)
                  ? "正在读取当日内容…"
                  : earlyResearch ? "当前筛选没有已识别的早期线索。关闭早期投研模式可查看全部内容。" : "当前日期、分类和阅读范围内暂无内容。"}
              </p>
            </div>
          ) : (
            <div className="space-y-4">
              {articleCards.map(card => (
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

                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      {card.section === "awards" && <ProjectVitality value={card.vitality} />}
                      {backendOnline && <button type="button" className="font-semibold text-[var(--pv-link)] hover:underline underline-offset-4"
                        onClick={() => onDiligence({ id: card.id, query: card.title })}>项目尽调</button>}
                    </div>
                  </div>

                  <ProjectEvidenceDates {...card} />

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
                  （{dayRuns.length > 0 ? `${dayRuns.length} 次运行` : "暂无运行记录"} · {sourceCount} 条来源链接）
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
                                范围 {run.region} · 整批抓取成功 {run.fetchedOkCount} 条 · 拦截无效 {run.rejectedCount} 条 · 引擎 {run.aiProviderUsed}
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
                                          setRawSnapshot(null);
                                          const snap = await fetchRawSnapshot(log.url, log.snapshotSha256).catch(() => null);
                                          if (snap) setRawSnapshot({ ...snap, jobId: run.jobId });
                                          else setActionError("原文快照读取失败。");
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
                            来源链接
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
                        {runSnapshotLabel(rawSnapshot)} · {rawSnapshot.url}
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
