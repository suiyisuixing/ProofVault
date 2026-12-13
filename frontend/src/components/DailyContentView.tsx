import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  ContentSection,
  DailyArchiveDetail,
  DailyArchiveSummary,
  DailyArticleLink,
  RegionScope,
  RunAuditDetail,
  RunAuditSummary,
  SystemSettingsView
} from "../types/intelligence";
import {
  exportRecordsFile,
  isNativeMacShell,
  localCalendarDay,
  fetchDailyArchiveDetail,
  fetchDailyArchives,
  fetchRunAuditDetail,
  patchWorkspaceTracking,
  saveClientFile,
  sectionDisplayLabel
} from "../services/apiClient";
import {
  IconAward,
  IconBook,
  IconCalendar,
  IconCheck,
  IconChevronDown,
  IconDownload,
  IconExternal,
  IconGlobe,
  IconGithub,
  IconRadar,
  IconRefresh,
  IconSettings,
  IconSidebar,
  IconShield
} from "./Icons";
import { DAILY_SECTIONS, filterDailyItems, matchesReading, readingPreview, READING_REGIONS } from "../dailyReading";
import { vitalityLabel } from "../researchReading";
import { applyEarlyResearch } from "../workspaceReading";
import { EarlyResearchToggle } from "./EarlyResearchToggle";
import { ArticleEvidenceDates, BusinessDate, DisciplineToggle, ProjectEvidenceDates, ProjectVitality } from "./ProjectEvidenceDates";
import { AuditEvidenceDrawer, type AuditDrawerRequest } from "./AuditEvidenceDrawer";
import { archiveAudit, businessLink, businessText, EvidenceBadge, evidenceCount, legacyMetricCount } from "./ExecutiveEvidence";

// Keep the full source list in the evidence drawer. Multiple search URLs can
// carry the same long project description, which is not a useful link label.
export function readingLinks(links: readonly DailyArticleLink[], primary?: string) {
  const seen = new Set([primary]);
  const result = [];
  for (const link of links) {
    const url = businessLink(link.url);
    if (!url || seen.has(url)) continue;
    const parsed = new URL(url);
    const host = parsed.hostname.replace(/^www\./, "");
    const isListing = host === "devpost.com" && parsed.pathname === "/software" && parsed.searchParams.has("query");
    const key = isListing ? parsed.origin + parsed.pathname : url;
    if (seen.has(key)) continue;
    seen.add(key);
    const title = businessText(link.label).trim();
    const label = isListing ? "Devpost 搜索结果" : title && title.length <= 24 ? title : host;
    result.push({ url, label, title });
    if (result.length === (primary ? 2 : 3)) break;
  }
  return result;
}

interface Props {
  viewRegion: RegionScope;
  onViewRegionChange: (region: RegionScope) => void;
  sectionFilter: ContentSection;
  onSectionChange: (section: ContentSection) => void;
  readingDate: string;
  onReadingDate: (date: string) => void;
  position: React.RefObject<{ date: string; top: number }>;
  localOnly: boolean;
  booting: boolean;
  settingsReady: boolean | null;
  onReconnect: () => Promise<boolean>;
  onWatchlist: (id: string) => void;
  backendOnline: boolean;
  settings: SystemSettingsView;
  collecting: boolean;
  onRequestSectionUpdate: (section: ContentSection) => void;
  expandedArticles: string[];
  onToggleArticle: (id: string) => void;
  showArchive: boolean | null;
  onShowArchive: (show: boolean) => void;
  onOpenGenerationSettings: () => void;
  showAllDisciplines?: boolean;
  onShowAllDisciplines?: (enabled: boolean) => void;
  refreshTrigger: number;
  earlyResearch: boolean;
  onEarlyResearchChange: (enabled: boolean) => void;
  onDiligence: (target: { id?: string; query?: string }) => void;
  onOpenExample: () => void;
  onImportList: () => void;
}

export const DailyContentView: React.FC<Props> = ({
  sectionFilter,
  onSectionChange,
  viewRegion,
  onViewRegionChange,
  backendOnline,
  readingDate,
  onReadingDate,
  position,
  localOnly,
  booting,
  settingsReady,
  onReconnect,
  onWatchlist,
  settings,
  collecting,
  onRequestSectionUpdate,
  expandedArticles,
  onToggleArticle,
  showArchive,
  onShowArchive,
  onOpenGenerationSettings,
  showAllDisciplines,
  onShowAllDisciplines,
  refreshTrigger,
  earlyResearch,
  onEarlyResearchChange,
  onDiligence,
  onOpenExample,
  onImportList
}) => {
  const [moreFilters, setMoreFilters] = useState(false);
  const [narrow, setNarrow] = useState(() => typeof window !== "undefined" && !!window.matchMedia?.("(max-width: 767px)").matches);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 767px)");
    const resize = () => setNarrow(media.matches);
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, []);
  const [batchExportMode, setBatchExportMode] = useState<boolean>(false);
  const [archives, setArchives] = useState<DailyArchiveSummary[]>([]);
  const [checkedDates, setCheckedDates] = useState<string[]>([]);
  const [readError, setReadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [detail, setDetail] = useState<DailyArchiveDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  const [pendingWatch, setPendingWatch] = useState<string[]>([]);
  const [added, setAdded] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [auditExpanded, setAuditExpanded] = useState(settings.auditDefaultExpanded);
  const [audit, setAudit] = useState<AuditDrawerRequest | null>(null);
  const [runDetailMap, setRunDetailMap] = useState<Record<string, RunAuditDetail>>({});
  const auditSequence = useRef(0);
  const reader = useRef<HTMLElement>(null);
  const activeDate = archives.find(item => item.date === readingDate)?.date ?? archives[0]?.date ?? "";
  const current = detail?.date === activeDate ? detail : null;
  const dayRuns = current?.runs ?? [];
  const watched = new Set([...(current?.watchedProjectIds ?? []), ...added]);

  useEffect(() => {
    setAuditExpanded(settings.auditDefaultExpanded);
  }, [settings.auditDefaultExpanded, activeDate]);

  // The archive is a dated snapshot. A change to a project note must never create a new reading day.
  useEffect(() => {
    let cancelled = false;
    if (!backendOnline) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setReadError("");
    fetchDailyArchives().then(({ items }) => {
      if (cancelled) return;
      const sorted = [...items].sort((a, b) => b.date.localeCompare(a.date));
      setArchives(sorted);
      setCheckedDates(previous => previous.filter(date => sorted.some(item => item.date === date)));
      if (!sorted.length) setDetail(null);
    }).catch(() => {
      if (!cancelled) setReadError("归档列表读取失败。请检查本地引擎后重试。");
    }).finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [backendOnline, refreshTrigger, retry]);

  useEffect(() => {
    let cancelled = false;
    setAudit(null);
    setRunDetailMap({});
    setActionError("");
    auditSequence.current++;
    if (!backendOnline || !activeDate) return;
    setReadError("");
    setDetail(null);
    fetchDailyArchiveDetail(activeDate).then(day => {
      if (cancelled) return;
      if (day.date !== activeDate || !day.articles?.length) {
        setReadError("当日归档已变更或无法读取。请重新加载。");
        return;
      }
      setDetail(day);
    }).catch(() => {
      if (!cancelled) setReadError("当日归档读取失败。请重试或选择其他日期。");
    });
    return () => { cancelled = true; auditSequence.current++; };
  }, [activeDate, backendOnline, archives]);

  useLayoutEffect(() => {
    if (!current || !reader.current || !position) return;
    reader.current.scrollTop = position.current.date === current.date ? position.current.top : 0;
  }, [current, position]);

  const dayCards = applyEarlyResearch(current?.articles ?? [], earlyResearch)
    .filter(card => showAllDisciplines || card.softwareTrack !== "other");
  const articleCards = filterDailyItems(dayCards, sectionFilter, viewRegion);
  const canExport = backendOnline && !loading && !readError && !!current && !saving;
  const canCollect = backendOnline && !localOnly && settingsReady && !collecting &&
    (sectionFilter !== "all" || settings.enabledSections.length > 0);
  const filtering = sectionFilter !== "all" || viewRegion !== "all" || earlyResearch || showAllDisciplines;
  const resetFilters = (allDisciplines = false) => {
    onSectionChange("all");
    onViewRegionChange("all");
    onEarlyResearchChange(false);
    onShowAllDisciplines?.(allDisciplines);
  };

  async function addWatch(id: string) {
    if (!backendOnline || watched.has(id) || pendingWatch.includes(id)) return;
    setPendingWatch(previous => [...previous, id]);
    setActionError("");
    try {
      // Do not change follow-up state, notes, or a paused automatic schedule.
      const entry = await patchWorkspaceTracking(id, { watching: true });
      if (entry.id !== id || !entry.watching) throw new Error("盯盘状态未确认，请重新加载");
      setAdded(previous => [...previous, id]);
    } catch (error) {
      setActionError("加入盯盘池失败。" + (error instanceof Error ? error.message : "请重试。"));
    } finally {
      setPendingWatch(previous => previous.filter(key => key !== id));
    }
  }

  const exportDates = async (format: "zip" | "markdown", dates: string[]) => {
    if (!canExport || !dates.length) return;
    setActionError("");
    setSaving(true);
    try {
      await exportRecordsFile([], format, true, {
        dates, section: sectionFilter, region: viewRegion, groupByDate: true, includeAuditTrail: format === "zip",
        earlyResearch, softwareOnly: !showAllDisciplines
      });
    } catch (error) {
      setActionError(`导出失败：${error instanceof Error ? error.message : "请重试"}`);
    } finally {
      setSaving(false);
    }
  };

  const saveDay = async () => {
    if (!canExport || !articleCards.length) return;
    setActionError("");
    setSaving(true);
    try {
      const archive = await fetchDailyArchiveDetail(activeDate, sectionFilter, viewRegion, undefined, earlyResearch, !showAllDisciplines);
      if (archive.date !== activeDate || !archive.markdown || !matchesReading(archive, articleCards)) {
        throw new Error("归档或筛选结果已变化，请重新加载后导出。");
      }
      saveClientFile(`ProofVault_${activeDate}_${sectionHeading}.md`, archive.markdown, "text/markdown;charset=utf-8");
    } catch (error) {
      setActionError(`导出失败：${error instanceof Error ? error.message : "请重试"}`);
    } finally {
      setSaving(false);
    }
  };

  async function openRunAudit(run: RunAuditSummary) {
    const sequence = ++auditSequence.current;
    const loaded = runDetailMap[run.jobId] ?? (backendOnline ? await fetchRunAuditDetail(run.jobId).catch(() => null) : null);
    if (sequence !== auditSequence.current) return;
    if (!loaded) {
      setActionError("运行凭证读取失败。");
      return;
    }
    if (!runDetailMap[run.jobId]) setRunDetailMap(previous => ({ ...previous, [run.jobId]: loaded }));
    setAudit({
      title: run.query || "当日采集核验",
      initialTab: "sources",
      evidence: loaded.urlLogs.map(log => ({
        url: log.url, label: log.outcome === "accepted" ? "已入选采集来源" : "已排除采集来源",
        kind: "公开来源", httpStatus: log.httpCode, fetchedAt: log.fetchedAt, quote: log.reason,
        sha256: log.snapshotSha256, allowLatest: Boolean(log.snapshotPath)
      })),
      claims: [
        { id: "queries", label: "检索词", value: loaded.queriesExecuted.join(" · ") },
        { id: "sources", label: "采集成功数", value: run.fetchedOkCount, detail: run.aiProviderUsed },
        { id: "rejected", label: "拦截无效来源数", value: run.rejectedCount }
      ]
    });
  }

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

  const scopeHint = `下次生成：${scopeLabel} · ${langLabel}`;
  const native = isNativeMacShell();
  const today = localCalendarDay();
  const isLatest = activeDate === archives[0]?.date;
  const waiting = booting || loading || (backendOnline && activeDate && !current && !readError);
  const hasHistory = archives.length > 0;
  const showDateRail = showArchive ?? (!narrow && archives.length > 1);
  const firstVisit = !hasHistory && backendOnline && !waiting && !readError;
  const hidden = (current?.articles?.length ?? 0) - articleCards.length;
  const unsectioned = articleCards.filter(card => !card.section).length;
  const dayEvidence = articleCards.flatMap(card => card.links.map(link => ({
    url: link.url, label: link.label, kind: "公开来源"
  })));

  return (
    <div className="flex-1 flex flex-col md:flex-row min-h-0 overflow-hidden bg-[var(--pv-bg)]">
      {/* Left Collapsible Date Rail */}
      {showDateRail && hasHistory ? (
        <aside id="daily-dates" aria-label="历史归档" className="daily-dates w-full md:w-48 max-h-[45%] md:max-h-none shrink-0 bg-[var(--pv-bg-elevated)] border-b md:border-b-0 md:border-r border-[var(--pv-border)] flex flex-col overflow-hidden">
          <div className="daily-dates-heading">
            <span className="font-semibold inline-flex items-center gap-1.5">
              <IconCalendar className="w-3.5 h-3.5" />
              全部归档
            </span>
            <button
              type="button"
              aria-pressed={batchExportMode}
              onClick={() => {
                if (!batchExportMode && !checkedDates.length && activeDate) setCheckedDates([activeDate]);
                setBatchExportMode(v => !v);
              }}
              className="text-[var(--pv-link)] font-medium hover:underline"
            >
              {batchExportMode ? "完成" : "多日导出"}
            </button>
          </div>

          {batchExportMode ? (
            <div className="p-2.5 border-b border-[var(--pv-border)] bg-[var(--pv-surface)] space-y-2 text-xs">
              <p>按当前筛选导出所选日期</p>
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
                  disabled={!canExport || checkedDates.length === 0}
                  onClick={() => exportDates("markdown", checkedDates)}
                  className="flex-1 px-2 py-1.5 rounded-lg bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold disabled:opacity-50"
                >
                  合并导出 .md
                </button>
                <button
                  type="button"
                  disabled={!canExport || checkedDates.length === 0}
                  title={backendOnline ? "按日期导出 ZIP" : "ZIP 导出需要连接本地引擎"}
                  onClick={() => exportDates("zip", checkedDates)}
                  className="px-2 py-1.5 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text)] font-semibold disabled:opacity-50"
                >
                  .zip
                </button>
              </div>
            </div>
          ) : null}

          <div className="daily-date-list flex-1 overflow-y-auto" onKeyDown={event => {
            if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
            const rows = Array.from(event.currentTarget.querySelectorAll("button"));
            const i = rows.indexOf(event.target as HTMLButtonElement);
            if (i < 0) return;
            const next = { ArrowUp: i - 1, ArrowDown: i + 1, Home: 0, End: rows.length - 1 };
            if (!Object.hasOwn(next, event.key)) return;
            event.preventDefault();
            rows[next[event.key as keyof typeof next]]?.focus();
          }}>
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
                  <div key={item.date} className="daily-date-item" data-selected={selected}>
                    {batchExportMode ? (
                        <input
                          type="checkbox"
                          aria-label={`选择 ${item.date} 导出`}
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
                    <button type="button" aria-pressed={selected} className="tabular"
                      title={`${item.date} · 国内 ${item.cnCount} · 海外 ${item.globalCount}`}
                      aria-label={`${item.date === today ? "今天 " : ""}${item.date}，${item.projectCount} 条，国内 ${item.cnCount}，海外 ${item.globalCount}`}
                      onClick={() => {
                        if (!selected) onReadingDate(item.date);
                        if (narrow && !batchExportMode) onShowArchive(false);
                      }}>
                      {selected && <IconCheck />}
                      <time dateTime={item.date}>{item.date === today ? "今天" : item.date}</time>
                      <span>{item.projectCount} 条</span>
                    </button>
                  </div>
                );
              })
            )}
          </div>
        </aside>
      ) : null}

      {/* Main Clean Editorial Mini-Article Reading Stream */}
      <main ref={reader} aria-label="线索发现流"
        onScroll={event => { if (current) position.current = { date: activeDate, top: event.currentTarget.scrollTop }; }}
        className="daily-reader flex-1 min-w-0 min-h-0 overflow-y-auto">
        <div className="max-w-5xl mx-auto">
          {!firstVisit && <>
            <header className="daily-heading">
              <div>
                <div className="flex items-center gap-2">
                  {hasHistory && (
                    <button type="button" data-pv-command="sidebar" aria-expanded={showDateRail}
                      aria-controls={showDateRail ? "daily-dates" : undefined}
                      title={(showDateRail ? "隐藏归档侧栏" : "查看历史日期和多日导出") + (native ? " (⌃⌘S)" : "")}
                      aria-label={showDateRail ? "隐藏归档侧栏" : "历史日期"}
                      onClick={() => onShowArchive(!showDateRail)} className="daily-date">
                      <IconSidebar className="w-[1.125rem] h-[1.125rem]" />
                    </button>
                  )}
                  <h2 className="text-lg sm:text-xl font-bold tracking-tight">
                    {activeDate ? `${activeDate} · ` : ""}{sectionHeading}
                  </h2>
                </div>
                <div className="daily-status" aria-live="polite">
                  {waiting ? "正在读取线索…" : current && <>
                    <span>{isLatest ? activeDate === today ? "今日归档" : "最近归档" : "历史归档"} · {articleCards.length}
                      {hidden > 0 && ` / ${current.articles?.length}`} 条</span>
                    {unsectioned > 0 && <span>含 {unsectioned} 条未分类</span>}
                    {!isLatest && <button type="button" onClick={() => onReadingDate("")}>回到最新</button>}
                  </>}
                  {backendOnline && !waiting && !readError && <button type="button" aria-label="刷新归档"
                    data-pv-command="refresh" title={"重新读取本地归档，不联网采集" + (native ? " (⌘R)" : "")} onClick={() => setRetry(n => n + 1)}><IconRefresh /></button>}
                  {filtering && <button type="button" onClick={() => resetFilters()}>清除筛选</button>}
                </div>
              </div>
              <div className="daily-actions">
                <button type="button" disabled={!canExport || !articleCards.length} onClick={() => void saveDay()}
                  title="把当前显示的线索保存为 Markdown" className="executive-button">
                  <IconDownload /> {saving ? "正在保存…" : "保存 .md"}
                </button>
                <button type="button" onClick={onOpenGenerationSettings} aria-label="采集设置"
                  title={`采集设置 · ${scopeHint}`} className="executive-button daily-options">
                  <IconSettings /><span>采集设置</span>
                </button>
                <button type="button" disabled={!canCollect} onClick={() => onRequestSectionUpdate(sectionFilter)}
                  className="executive-button is-primary" title={scopeHint}>
                  <IconRefresh /> {collecting ? "采集中…" : updateButtonLabel}
                </button>
              </div>
            </header>
            <div className="daily-filters">
              <div role="group" aria-label="每日内容分类" className="daily-types">
                {DAILY_SECTIONS.map(section => (
                  <button key={section.id} type="button" aria-pressed={sectionFilter === section.id}
                    onClick={() => onSectionChange(section.id)}>
                    {section.label} <span className="tabular">{filterDailyItems(dayCards, section.id, viewRegion).length}</span>
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-2">
                <div role="group" aria-label="阅读范围" className="daily-regions">
                  {READING_REGIONS.map(region => (
                    <button key={region.id} type="button" aria-pressed={viewRegion === region.id}
                      onClick={() => onViewRegionChange(region.id)}>
                      {region.label} <span className="tabular">{filterDailyItems(dayCards, sectionFilter, region.id).length}</span>
                    </button>
                  ))}
                </div>
                <button type="button" className="daily-more" aria-expanded={moreFilters}
                  aria-controls="daily-more-filters" onClick={() => setMoreFilters(value => !value)}>
                  {moreFilters ? "收起筛选" : [earlyResearch && "早期投研", showAllDisciplines && "全学科"].filter(Boolean).join(" · ") || "更多筛选"}
                  <IconChevronDown className={`h-3.5 w-3.5 shrink-0 ${moreFilters ? "rotate-180" : ""}`} />
                </button>
              </div>
            </div>
            <div id="daily-more-filters" hidden={!moreFilters}>
              <div className="flex flex-wrap items-center gap-x-5 gap-y-2 py-1">
                <EarlyResearchToggle enabled={earlyResearch} onChange={onEarlyResearchChange} />
                {onShowAllDisciplines && <DisciplineToggle enabled={Boolean(showAllDisciplines)} onChange={onShowAllDisciplines} />}
              </div>
            </div>
          </>}

          {!booting && (!backendOnline || readError || actionError || localOnly || settingsReady === false ||
            (!settings.enabledSections.length && sectionFilter === "all")) && (
            <div className="flex flex-wrap justify-between items-center gap-2 rounded-lg bg-[var(--pv-award-bg)] px-4 py-3 text-sm text-[var(--pv-award-fg)]"
              role={!backendOnline || readError || actionError ? "alert" : "status"}>
              <span>{!backendOnline ? "本地引擎未连接。暂时无法读取新归档或导出。" :
                readError || actionError || (localOnly ? "当前仅浏览本地归档和库内结果，已暂停联网采集。" :
                  !settingsReady ? "尚未读取采集设置，请重新连接。" : "尚未启用采集板块。请在生成设置中选择板块。")}</span>
              {(!backendOnline || settingsReady === false || readError) &&
                <button type="button" className="underline" onClick={() => {
                  if (!backendOnline || settingsReady === false) void onReconnect();
                  else setRetry(value => value + 1);
                }}>重新加载</button>}
              {actionError && !readError && <button type="button" className="underline" onClick={() => setRetry(value => value + 1)}>重新读取归档</button>}
              {actionError && !readError && <button type="button" onClick={() => setActionError("")}>关闭提示</button>}
            </div>
          )}
          {firstVisit ? (
            <section aria-labelledby="daily-start" className="daily-start">
              <div className="space-y-2">
                <IconRadar className="w-12 h-12 mx-auto mb-5 text-[var(--pv-link)]" />
                <h2 id="daily-start" className="text-xl sm:text-2xl font-semibold tracking-tight">开始今天的线索发现</h2>
                <p className="text-sm text-[var(--pv-text-secondary)]">
                  {localOnly ? "联网后可采集新线索。你可以先打开本地范例，查看原文和快照。" :
                    "浏览论文、获奖作品和开源项目。采集后按日期归档，随时回查来源。"}
                </p>
              </div>
              <div className="flex flex-col items-center gap-3">
                <button type="button" className="executive-button is-primary"
                  disabled={!canCollect || settings.enabledSections.length === 0}
                  onClick={() => { resetFilters(); onRequestSectionUpdate("all"); }}>
                  <IconRefresh /> {collecting ? "采集中…" : "采集今日线索"}
                </button>
                <button type="button" onClick={onOpenGenerationSettings}
                  className="inline-flex items-center gap-1 text-sm font-medium text-[var(--pv-link)] hover:underline">
                  <IconGlobe /> 采集设置 · {scopeLabel} · {langLabel}
                </button>
              </div>
              <div className="grid gap-5 border-t border-[var(--pv-border)] pt-6 sm:grid-cols-2">
                <div className="space-y-2">
                  <button type="button" className="executive-button" onClick={onOpenExample}>
                    <IconBook /> 查看 Project Blackbox 真实范例
                  </button>
                  <p className="text-sm text-[var(--pv-text-secondary)]">核对获奖记录、仓库归属和赛后提交。</p>
                </div>
                <div className="space-y-2">
                  <button type="button" className="executive-button" onClick={onImportList}>
                    <IconAward /> 导入获奖名单
                  </button>
                  <p className="text-sm text-[var(--pv-text-secondary)]">粘贴名单，或导入 Excel、CSV 和文本型 PDF。</p>
                </div>
              </div>
            </section>
          ) : articleCards.length === 0 ? (
            <div className="executive-card p-6 sm:p-8 space-y-2">
              <h3 className="font-semibold text-lg">{waiting ? "正在读取当日内容…" :
                readError ? "归档暂时不可用" : !backendOnline ? "等待引擎连接" :
                hidden ? "当前筛选下没有线索" : "还没有每日归档"}</h3>
              {!waiting && backendOnline && !readError && <p className="text-sm text-[var(--pv-text-secondary)]">
                {hidden ? `当日共 ${hidden} 条记录。调整分类、阅读范围或学科即可查看。` :
                  localOnly ? "这里会保留每次采集时的原文和来源。已有项目可在库内搜索。" :
                  `选择「${updateButtonLabel}」开始采集，或输入关键词搜索。采集完成后，线索会按日期归档。`}
              </p>}
              {hidden > 0 && !waiting && !readError && backendOnline && <button type="button"
                className="text-sm font-semibold text-[var(--pv-link)] hover:underline"
                onClick={() => resetFilters(true)}>显示当日全部记录</button>}
            </div>
          ) : (
            <div className="space-y-3">
              {articleCards.map(card => {
                const archive = { name: card.title, sources: card.sources ?? [], metrics: card.metrics ?? [],
                  unverifiedMetrics: card.unverifiedMetrics };
                const pending = legacyMetricCount(archive);
                const evidence = archive.sources.length ? archiveAudit(archive) : {
                  title: card.title, evidence: card.links.map(link => ({ url: link.url, label: link.label }))
                };
                const primary = businessLink(card.primaryUrl);
                const links = readingLinks(card.links, primary);
                const articleKey = activeDate + "/" + card.id;
                const expanded = expandedArticles.includes(articleKey);
                const paragraphs = card.paragraphs.map(businessText).filter(Boolean);
                const preview = readingPreview(paragraphs);
                const hasDetails = preview !== paragraphs;
                const highlights = card.highlights.filter(item => card.metricHighlightRefs?.[item] != null ||
                  (item !== card.updatedBadge && (card.section !== "awards" || item !== vitalityLabel(card.vitality))));
                return <article key={articleKey} className="executive-card daily-article">
                  <div className="daily-byline">
                    <span className="daily-category">
                      {card.section === "papers" ? <IconBook className="w-3.5 h-3.5" />
                        : card.section === "awards" ? <IconAward />
                        : card.section === "github" ? <IconGithub /> : null}
                      {sectionDisplayLabel(card.section, settings.outputLanguage)}
                    </span>
                    <span>{card.regionLabel}</span>
                    {primary && <span className="daily-domain">{new URL(primary).hostname.replace(/^www\./, "")}</span>}
                    {card.updatedBadge && <span className="executive-chip" data-tone="review">{businessText(card.updatedBadge)}</span>}
                    {card.section === "awards" && <ProjectVitality value={card.vitality} />}
                    {card.editorialOrigin === "model_summary" && <span>模型概括</span>}
                  </div>
                  <h3>
                    {primary ? <a href={primary} target="_blank" rel="noreferrer" title="打开原文">
                      {businessText(card.title)}<IconExternal className="inline-block w-3.5 h-3.5 ml-1.5 text-[var(--pv-link)]" />
                    </a> : businessText(card.title)}
                  </h3>
                  {card.section === "papers" && !card.latestActivityAt && !card.activityObservedAt
                    && !card.latestCommitAt && !card.latestReleaseAt && !card.activityLimits?.length
                    ? <ArticleEvidenceDates publishedAt={card.eventDate} capturedAt={card.firstCapturedAt} />
                    : <ProjectEvidenceDates {...card} compact />}

                  {!!paragraphs.length && <div className="daily-prose">
                    {(expanded ? paragraphs : preview).map((paragraph, i) => <p key={i}>{paragraph}</p>)}
                  </div>}
                  {(highlights.length > 0 || pending > 0) && <div className="flex flex-wrap items-center gap-1.5">
                    {highlights.map((item, index) => <button key={index} type="button" aria-haspopup="dialog"
                      onClick={() => {
                        const metricIndex = card.metricHighlightRefs?.[item];
                        setAudit(typeof metricIndex === "number" && archive.metrics[metricIndex]
                          ? { ...evidence, focusClaim: String(metricIndex) } : { ...evidence, initialTab: "sources" });
                      }} className="executive-chip hover:underline">
                      {businessText(item)}
                    </button>)}
                    {pending > 0 && <button type="button" aria-haspopup="dialog" onClick={() => setAudit(evidence)}
                      className="text-xs text-[var(--pv-award-fg)] hover:underline">{pending} 项旧版指标待复核</button>}
                  </div>}
                  <footer className="daily-footer">
                    {(hasDetails || links.length > 0) && <div>
                      {hasDetails && <button type="button" aria-expanded={expanded} onClick={() => onToggleArticle(articleKey)}>
                        {expanded ? "收起正文" : "展开正文"} <IconChevronDown className={`h-3.5 w-3.5 shrink-0 ${expanded ? "rotate-180" : ""}`} />
                      </button>}
                      {links.map(link => <a key={link.url} href={link.url} title={link.title} target="_blank" rel="noopener noreferrer">
                        {link.label} <IconExternal className="h-3 w-3 shrink-0" />
                      </a>)}
                    </div>}
                    <div>
                      <EvidenceBadge count={evidenceCount(evidence.evidence ?? [])} onClick={() => setAudit(evidence)} />
                      {backendOnline && <button type="button" disabled={pendingWatch.includes(card.id)}
                        title={watched.has(card.id) ? "在盯盘池中查看" : undefined}
                        onClick={() => watched.has(card.id) ? onWatchlist(card.id) : void addWatch(card.id)}>
                        {watched.has(card.id) ? <><IconCheck />已在盯盘池</> : pendingWatch.includes(card.id) ? "正在加入…" : "加入盯盘池"}
                      </button>}
                      {backendOnline && <button type="button"
                        onClick={() => onDiligence({ id: card.id, query: card.title })}>项目尽调</button>}
                    </div>
                  </footer>
                </article>;
              })}
            </div>
          )}

          {current && <section aria-label="当日采集记录" className="py-4 text-sm">
            <button type="button" onClick={() => setAuditExpanded(value => !value)} aria-expanded={auditExpanded}
              className="inline-flex items-center gap-2 font-semibold text-[var(--pv-link)] hover:underline">
              <IconShield className="h-4 w-4" /> 当日采集凭证 <IconChevronDown className={`h-4 w-4 ${auditExpanded ? "rotate-180" : ""}`} />
            </button>
            {auditExpanded && <div className="mt-3 flex flex-wrap gap-3">
              {dayRuns.map(run => <button key={run.jobId} type="button" aria-haspopup="dialog"
                className="executive-chip" onClick={() => void openRunAudit(run)}>
                <BusinessDate value={run.startedAt} /> · {businessText(run.query || "当日采集")}
              </button>)}
              {!dayRuns.length && <button type="button" aria-haspopup="dialog" className="executive-chip"
                onClick={() => setAudit({ title: "当日来源凭证", initialTab: "sources", evidence: dayEvidence })}>查看当日来源</button>}
            </div>}
          </section>}
        </div>
      </main>
      <AuditEvidenceDrawer request={audit} onClose={() => setAudit(null)} />
    </div>
  );
};
