import { lazy, Suspense, useEffect, useRef, useState } from "react";
import {
  exportDiligenceBrief, exportDiligenceMemo, fetchDiligenceExamples, fetchWatchlist, fetchWorkspaceProject,
  patchWorkspaceTracking, refreshWatchlist, runDiligence
} from "../services/apiClient";
import type { DiligenceReport, TrackingPatch, TrackingState, WorkspaceChange, WorkspaceEntry } from "../types/workspace";
import { latestChanges, orderWatchlist, trackingLabels } from "../workspaceReading";
import { isRecentMajorChange } from "../executiveReading";
import { AuditEvidenceDrawer } from "./AuditEvidenceDrawer";
import { VitalityBadge } from "./ExecutiveEvidence";
import {
  DiligenceReportView, WorkspaceTime, workspaceButton, workspaceField, workspacePrimary
} from "./DiligenceReportView";
import "./WorkspaceView.css";

const BatchDiligenceView = lazy(() => import("./BatchDiligenceView").then(module => ({ default: module.BatchDiligenceView })));

type Mode = "diligence" | "watchlist";
const passOptions = ["工程证据不足", "赛后未见提交", "成熟机构竞品覆盖"];
const statusText = "text-sm text-[var(--pv-text-secondary)]";
const alertText = "text-sm text-[var(--pv-stale-fg)]";

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

const momentFormat = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", timeZoneName: "short", hour12: false,
});

function WorkspaceMoment({ value }: { value?: string }) {
  const timestamp = Date.parse(value ?? "");
  return Number.isFinite(timestamp) ? <time dateTime={value}>{momentFormat.format(timestamp)}</time> : <>待核验</>;
}

function WatchSchedule({ entry }: { entry: WorkspaceEntry }) {
  if (entry.watchPaused) return <>已暂停复测</>;
  if (!entry.intervalHours) return <>仅手动复测</>;
  return <>每 {entry.intervalHours} 小时复测 · 下次 <WorkspaceMoment value={entry.nextCheckAt} /></>;
}

function EntryTracking({ entry, onPatch, busy, canExport }: {
  entry: WorkspaceEntry; onPatch: (patch: TrackingPatch) => Promise<boolean>; busy: boolean; canExport: boolean;
}) {
  const state = entry.state;
  const [notesDraft, setNotesDraft] = useState<string | null>(null);
  const [reasons, setReasons] = useState(entry.passReasons);
  const [custom, setCustom] = useState("");
  const [interval, setIntervalHours] = useState(entry.intervalHours);
  const [includeNotes, setIncludeNotes] = useState(false);
  const [exporting, setExporting] = useState<"html" | "markdown" | null>(null);
  const [exportError, setExportError] = useState("");
  const [saved, setSaved] = useState(false);
  const exportRequest = useRef<AbortController | null>(null);
  const notes = notesDraft ?? entry.notes;
  const notesDirty = notes !== entry.notes;
  const needsNotesSave = includeNotes && notesDirty;
  const capturedAt = entry.report?.capturedAt;

  useEffect(() => () => exportRequest.current?.abort(), [canExport, capturedAt, entry.notesRevision]);

  function addReason(value: string) {
    const next = value.trim();
    if (next && !reasons.includes(next) && reasons.length < 12) setReasons([...reasons, next]);
    setCustom("");
    setSaved(false);
  }

  async function saveTracking(event: React.FormEvent) {
    event.preventDefault();
    const pendingReason = state === "pass" ? custom.trim() : "";
    const nextReasons = pendingReason && !reasons.includes(pendingReason) && reasons.length < 12 ? [...reasons, pendingReason] : reasons;
    setSaved(false);
    if (await onPatch({
      ...(notesDirty ? { notes } : {}),
      passReasons: nextReasons,
      intervalHours: interval,
      ...(entry.intervalHours !== interval && interval === 0 ? { watchPaused: false } : {}),
    })) {
      setNotesDraft(null);
      setReasons(nextReasons);
      if (pendingReason) setCustom("");
      setSaved(true);
    }
  }

  async function exportMemo(format: "html" | "markdown") {
    if (!canExport || !capturedAt || (format === "markdown" && needsNotesSave)) return;
    const controller = new AbortController();
    exportRequest.current = controller;
    setExporting(format);
    setExportError("");
    try {
      const target = { expectedCapturedAt: capturedAt, signal: controller.signal };
      if (format === "html") await exportDiligenceBrief("project", entry.id, target);
      else await exportDiligenceMemo(entry.id, includeNotes, { ...target, notesRevision: entry.notesRevision });
    } catch (error) {
      if (!controller.signal.aborted) setExportError(errorText(error, "尽调底稿导出失败。"));
    } finally {
      if (exportRequest.current === controller) {
        exportRequest.current = null;
        setExporting(null);
      }
    }
  }

  return (
    <section aria-label="项目盯盘和跟进" className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className={workspaceButton} disabled={busy}
          onClick={() => void onPatch({ watching: !entry.watching })}
          aria-pressed={entry.watching}
        >{entry.watching ? "移出盯盘池" : "加入盯盘池"}</button>
        {entry.watching && <>
          <span role="status" className={statusText}><WatchSchedule entry={entry} /></span>
          {(entry.intervalHours > 0 || entry.watchPaused) && (
            <button type="button" className={workspaceButton} disabled={busy}
              onClick={() => void onPatch({ watchPaused: !entry.watchPaused })}>
              {entry.watchPaused ? "恢复复测" : "暂停复测"}
            </button>
          )}
        </>}
        {entry.report && (
          <>
            <button type="button" className={workspaceButton} disabled={!canExport || busy || Boolean(exporting)} onClick={() => void exportMemo("html")}>
              {exporting === "html" ? "正在生成…" : "导出调查简报 .html"}
            </button>
            <button type="button" className={workspaceButton} disabled={!canExport || busy || Boolean(exporting) || needsNotesSave} onClick={() => void exportMemo("markdown")}>
              {exporting === "markdown" ? "正在导出…" : "导出尽调底稿 .md"}
            </button>
            <label className="inline-flex items-center gap-1.5 text-xs text-[var(--pv-text-secondary)]">
              <input type="checkbox" checked={includeNotes} disabled={!canExport || Boolean(exporting)}
                onChange={event => setIncludeNotes(event.target.checked)} />
              Markdown 附带私人笔记
            </label>
          </>
        )}
      </div>
      {needsNotesSave && <p role="status" className={statusText}>请保存私人笔记后再附带导出，或取消勾选后导出。</p>}
      {exportError && <p role="alert" className={alertText}>{exportError}</p>}
      {entry.lastRefreshError && <p role="status" className={alertText}>
        上次复测失败 <WorkspaceMoment value={entry.lastAttemptAt} /> · {entry.lastRefreshError}
      </p>}
      <details>
        <summary className="w-fit cursor-pointer rounded text-sm font-semibold text-[var(--pv-link)] focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)]">
          跟进与笔记 <span className="font-normal text-[var(--pv-text-secondary)]">· {trackingLabels[entry.state]}</span>
        </summary>
        <form onSubmit={event => void saveTracking(event)} className="mt-3 space-y-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="grid gap-1 text-xs text-[var(--pv-text-secondary)]">自动复测间隔
              <select value={interval} className={workspaceField} disabled={busy} onChange={event => {
                setIntervalHours(Number(event.target.value));
                setSaved(false);
              }}>
                {!([0, 6, 12, 24, 48, 72, 168].includes(interval)) && <option value={interval}>{interval} 小时</option>}
                <option value={0}>仅手动复测</option>
                {[6, 12, 24, 48, 72, 168].map(hours => <option key={hours} value={hours}>每 {hours} 小时</option>)}
              </select>
            </label>
          </div>
          {state === "pass" && (
            <fieldset className="space-y-2">
              <legend className="mb-2 text-xs text-[var(--pv-text-secondary)]">Pass 原因</legend>
              <div className="flex flex-wrap gap-x-4 gap-y-2 text-sm">
                {Array.from(new Set([...passOptions, ...reasons])).map(reason => (
                  <label key={reason} className="inline-flex items-center gap-1.5">
                    <input type="checkbox" checked={reasons.includes(reason)} disabled={busy || reasons.length >= 12 && !reasons.includes(reason)} onChange={event => {
                      setReasons(event.target.checked ? [...reasons, reason] : reasons.filter(value => value !== reason));
                      setSaved(false);
                    }} /> {reason}
                  </label>
                ))}
              </div>
              <div className="flex flex-wrap gap-2">
                <input aria-label="新增 Pass 原因" value={custom} className={workspaceField + " min-w-0 flex-1"}
                  maxLength={80} disabled={busy || reasons.length >= 12} onChange={event => { setCustom(event.target.value); setSaved(false); }}
                  placeholder="填写其他原因" />
                <button type="button" className={workspaceButton} disabled={busy || reasons.length >= 12 || !custom.trim()} onClick={() => addReason(custom)}>添加原因</button>
              </div>
            </fieldset>
          )}
          <label className="grid gap-1 text-xs text-[var(--pv-text-secondary)]">私人尽调笔记
            <textarea value={notes} onChange={event => { setNotesDraft(event.target.value); setSaved(false); }} rows={3} maxLength={14000}
              disabled={busy || Boolean(exporting)} className={workspaceField + " w-full resize-y"} />
          </label>
          <div className="flex flex-wrap items-center gap-3">
            <button type="submit" className={workspacePrimary} disabled={busy}>{busy ? "正在保存…" : "保存跟进"}</button>
            {saved && <span role="status" className="text-xs text-[var(--pv-verified-fg)]">跟进记录已保存。</span>}
          </div>
        </form>
      </details>
    </section>
  );
}

export function ChangeComparison({ change, project = "项目异动" }: { change: WorkspaceChange; project?: string }) {
  const [open, setOpen] = useState(false);
  return <div className="executive-change">
    <div><strong>{change.title}</strong><WorkspaceTime value={change.observedAt} /></div>
    <button type="button" className={workspaceButton} aria-haspopup="dialog" onClick={() => setOpen(true)}>核对新旧快照</button>
    <AuditEvidenceDrawer request={open ? { title: project, change, initialTab: "diff" } : null} onClose={() => setOpen(false)} />
  </div>;
}

type WatchFilter = "all" | "active" | "stalled" | "review" | "major";
const watchFilters: {value: WatchFilter; label: string}[] = [
  { value: "all", label: "盯盘项目总数" },
  { value: "active", label: "观测期内有赛后提交" },
  { value: "stalled", label: "只见赛前提交" },
  { value: "review", label: "待人工复核线索" },
  { value: "major", label: "近 7 日重大异动" }
];

function projectMatchesWatchFilter(entry: WorkspaceEntry, filter: WatchFilter): boolean {
  const vitality = entry.report?.vitality ?? entry.report?.investorSignals?.vitality;
  switch (filter) {
    case "all": return true;
    case "active": return vitality === "recent_post_award_maintenance";
    case "stalled": return vitality === "pre_award_only_stalled";
    case "review": return vitality !== "recent_post_award_maintenance" && vitality !== "pre_award_only_stalled";
    case "major": return entry.changes.some(change => isRecentMajorChange(change));
  }
}

function FollowUpSelect({ entry, onChange, disabled }: {
  entry: WorkspaceEntry; onChange: (state: TrackingState) => void; disabled: boolean;
}) {
  return <label className="decision-follow-up">
    <span>跟进状态</span>
    <select aria-label="跟进状态" value={entry.state} disabled={disabled} onChange={event => onChange(event.target.value as TrackingState)}>
      {entry.state === "unread" && <option value="unread">{trackingLabels.unread}</option>}
      {(["review", "watching", "contacted", "pass"] as const).map(value => <option key={value} value={value}>{trackingLabels[value]}</option>)}
    </select>
  </label>;
}

interface Props {
  mode: Mode;
  backendOnline: boolean;
  booting?: boolean;
  inputMode?: "single" | "batch";
  onInputModeChange?: (value: "single" | "batch") => void;
  seed: { id?: string; query?: string } | null;
  onOpenDiligence: (id: string, query: string) => void;
}

export function DiligenceExamples({ examples }: { examples: DiligenceReport[] }) {
  if (!examples.length) return null;
  const [first, ...other] = examples;
  return (
    <section aria-labelledby="diligence-examples" className="space-y-3">
      <div className="executive-section-heading">
        <h3 id="diligence-examples">真实尽调范例</h3>
        <span>历史快照 · 点击证据查看来源</span>
      </div>
      <DiligenceReportView report={first} />
      {other.length > 0 && <details className="executive-example space-y-3">
        <summary>更多范例（{other.length}）</summary>
        {other.map(report => <DiligenceReportView key={report.key} report={report} />)}
      </details>}
    </section>
  );
}

export function WorkspaceView(props: Props) {
  const { mode, seed } = props;
  return <WorkspaceContent key={JSON.stringify([mode, seed?.id, seed?.query])} {...props} />;
}

function WorkspaceContent({ mode, backendOnline, booting, seed, onOpenDiligence, inputMode = "single", onInputModeChange }: Props) {
  const [examples, setExamples] = useState<DiligenceReport[]>([]);
  const [batchOpened, setBatchOpened] = useState(inputMode === "batch");
  const [query, setQuery] = useState(seed?.query ?? "");
  const [entry, setEntry] = useState<WorkspaceEntry | null>(null);
  const [watchlist, setWatchlist] = useState<WorkspaceEntry[]>([]);
  const [selectedId, setSelectedId] = useState(mode === "watchlist" ? seed?.id ?? "" : "");
  const [watchFilter, setWatchFilter] = useState<WatchFilter>("all");
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [reportCurrent, setReportCurrent] = useState(false);
  const diligenceRequest = useRef<AbortController | null>(null);
  const seedRequest = useRef<AbortController | null>(null);
  const [refreshErrors, setRefreshErrors] = useState<{ id: string; detail: string }[]>([]);
  const batchMode = mode === "diligence" && inputMode === "batch";
  const visibleWatchlist = orderWatchlist(watchlist).filter(item => projectMatchesWatchFilter(item, watchFilter));
  const picked = mode === "watchlist" ? visibleWatchlist.find(item => item.id === selectedId) ?? visibleWatchlist[0] : entry;

  useEffect(() => {
    if (!backendOnline || mode !== "diligence" || seed) return;
    const controller = new AbortController();
    fetchDiligenceExamples(controller.signal).then(result => {
      if (!controller.signal.aborted) setExamples(result.items);
    }).catch(() => undefined);
    return () => controller.abort();
  }, [backendOnline, mode, seed]);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    setRefreshErrors([]);
    if (mode === "diligence") {
      seedRequest.current = controller;
      setReportCurrent(false);
      setRunning(false);
    }
    const cleanup = () => {
      controller.abort();
      diligenceRequest.current?.abort();
    };
    if (!backendOnline || (mode === "diligence" && !seed?.id)) {
      setLoading(false);
      return cleanup;
    }
    setLoading(true);
    const done = () => { if (!controller.signal.aborted) setLoading(false); };
    const failed = (failure: unknown) => {
      if (!controller.signal.aborted) setError(errorText(failure, "读取投研记录失败。"));
    };
    if (mode === "watchlist") {
      fetchWatchlist(controller.signal).then(data => {
        if (!controller.signal.aborted) {
          setWatchlist(data.items);
          setSelectedId(current => data.items.find(item => item.id === current)?.id ?? orderWatchlist(data.items)[0]?.id ?? "");
        }
      }).catch(failed).finally(done);
    } else if (seed?.id) {
      fetchWorkspaceProject(seed.id, controller.signal).then(data => {
        if (!controller.signal.aborted) {
          setEntry(data);
          setQuery(data.query || seed.query || data.title);
          setReportCurrent(true);
        }
      }).catch(failed).finally(done);
    }
    return cleanup;
  }, [backendOnline, mode, seed?.id, seed?.query]);

  function changeQuery(value: string) {
    setQuery(value);
    if (value.trim() === query.trim()) return;
    seedRequest.current?.abort();
    diligenceRequest.current?.abort();
    setLoading(false);
    setRunning(false);
    setError("");
    setReportCurrent(false);
  }

  async function investigate(event: React.FormEvent) {
    event.preventDefault();
    const value = query.trim();
    if (!value || running || saving) return;
    const controller = new AbortController();
    diligenceRequest.current?.abort();
    diligenceRequest.current = controller;
    setRunning(true);
    setError("");
    setReportCurrent(false);
    try {
      const id = entry && value === entry.query ? entry.id : undefined;
      const result = await runDiligence(value, id, controller.signal);
      if (controller.signal.aborted) return;
      setEntry(result);
      setQuery(result.query || value);
      setReportCurrent(true);
    } catch (failure) {
      if (!controller.signal.aborted) setError(errorText(failure, "尽调运行失败，请检查项目输入后重试。"));
    } finally {
      if (diligenceRequest.current === controller) {
        diligenceRequest.current = null;
        if (!controller.signal.aborted) setRunning(false);
      }
    }
  }

  async function refreshAll() {
    setRunning(true);
    setError("");
    setRefreshErrors([]);
    try {
      const data = await refreshWatchlist();
      setWatchlist(data.items);
      setRefreshErrors(data.errors ?? []);
      setSelectedId(current => data.items.find(item => item.id === current)?.id ?? orderWatchlist(data.items)[0]?.id ?? "");
    } catch (failure) {
      setError(errorText(failure, "批量复测失败，请稍后重试。"));
    } finally {
      setRunning(false);
    }
  }

  async function patch(patchData: TrackingPatch): Promise<boolean> {
    if (!picked) return false;
    setSaving(true);
    setError("");
    try {
      const result = await patchWorkspaceTracking(picked.id, patchData);
      if (mode === "diligence") setEntry(result);
      else {
        const next = watchlist.flatMap(item => item.id === result.id ? (result.watching ? [result] : []) : [item]);
        setWatchlist(next);
        if (!result.watching) setSelectedId(current => current === result.id ? orderWatchlist(next)[0]?.id ?? "" : current);
      }
      return true;
    } catch (failure) {
      setError(errorText(failure, "保存跟进失败。"));
      return false;
    } finally {
      setSaving(false);
    }
  }

  return (
    <main aria-labelledby="workspace-heading" className="executive-page pv-workspace min-h-0 min-w-0 flex-1 overflow-y-auto">
      <div className="executive-content">
        <header className="executive-page-heading">
          <h2 id="workspace-heading">{mode === "diligence" ? "项目与名单穿透尽调" : "盯盘与异动台"}</h2>
          {mode === "diligence" && <div role="group" aria-label="尽调输入方式" className="executive-segment">
            {([
              ["single", "单项目尽调"], ["batch", "获奖名单批量尽调"]
            ] as const).map(([value, label]) => (
              <button key={value} type="button" aria-pressed={inputMode === value}
                className="executive-segment-button"
                onClick={() => {
                  if (value === "batch") setBatchOpened(true);
                  onInputModeChange?.(value);
                }}>{label}</button>
            ))}
          </div>}
          {mode === "watchlist" && watchlist.length > 0 && <button type="button" className={workspacePrimary}
            disabled={!backendOnline || loading || running || saving || !watchlist.some(item => !item.watchPaused)}
            onClick={() => void refreshAll()}>{running ? "正在复测…" : "批量复测盯盘池"}</button>}
        </header>
        {/* Keep the draft, selected file and running checks when switching input modes. */}
        {mode === "diligence" && (batchOpened || inputMode === "batch") &&
          <div hidden={inputMode !== "batch"}>
            <Suspense fallback={<p role="status" className={statusText}>正在加载名单…</p>}>
              <BatchDiligenceView backendOnline={backendOnline} />
            </Suspense>
          </div>}
        {mode === "diligence" && inputMode === "single" && (
          <div className="space-y-2">
            <form role="search" aria-label="输入尽调目标" className="executive-entry-form" onSubmit={event => void investigate(event)}>
              <input type="search" aria-label="项目名称或公开链接" aria-describedby="diligence-source-help"
                placeholder="输入项目名称，或粘贴公开链接" value={query} onChange={event => changeQuery(event.target.value)} maxLength={500}
                className={workspaceField + " w-full min-w-0"} />
              <button type="submit" className={workspacePrimary} disabled={!backendOnline || loading || running || saving || !query.trim()}>
                {running ? "正在核验来源…" : entry?.report && query.trim() === entry.query ? "复查项目" : "开始尽调"}
              </button>
            </form>
            <p id="diligence-source-help" className="text-xs text-[var(--pv-text-secondary)]">支持 GitHub、Gitee 仓库，arXiv 论文，Devpost 作品和公众号文章。</p>
            {entry?.report && !reportCurrent && <p role="status" className={alertText}>
              上一次成功报告 · {entry.report.title} · <WorkspaceMoment value={entry.report.capturedAt} />。请完成当前查询后再导出。
            </p>}
          </div>
        )}
        {!booting && !backendOnline && <p role="status" className={statusText}>本地记录暂时不可读取。可在设置中重新检查连接。</p>}
        {loading && !batchMode && <p role="status" className={statusText}>正在读取本地记录…</p>}
        {running && mode === "diligence" && inputMode === "single" && <span role="status" className="sr-only">正在核验公开证据…</span>}
        {error && !batchMode && <p role="alert" className={alertText}>{error}</p>}
        {refreshErrors.length > 0 && (
          <ul role="status" className="space-y-1 text-sm text-[var(--pv-stale-fg)]">
            {refreshErrors.map(error => <li key={error.id}>{watchlist.find(item => item.id === error.id)?.title ?? error.id} · {error.detail}</li>)}
          </ul>
        )}

        {mode === "watchlist" && backendOnline && !loading && !error && !watchlist.length && (
          <p className={"executive-card " + statusText}>盯盘池暂无项目。在「线索发现流」或尽调报告中点击「加入盯盘池」，即可在此跟进变化。</p>
        )}
        {mode === "watchlist" && watchlist.length > 0 && (
          <div aria-label="盯盘决策指标" className="executive-kpis">
            {watchFilters.map(({ value, label }) => (
              <button key={value} type="button" className="executive-kpi" aria-pressed={watchFilter === value} onClick={() => setWatchFilter(watchFilter === value ? "all" : value)}>
                <span>{label}</span><strong>{watchlist.filter(item => projectMatchesWatchFilter(item, value)).length}</strong>
              </button>
            ))}
          </div>
        )}
        {mode === "watchlist" && watchlist.length > 0 && (
          visibleWatchlist.length ? <ul aria-label="盯盘池项目" className="executive-card executive-watchlist divide-y divide-[var(--pv-border)]">
            {visibleWatchlist.map(item => (
              <li key={item.id}>
                <button type="button" aria-pressed={picked?.id === item.id} onClick={() => setSelectedId(item.id)}>
                  <span><strong>{item.title}</strong><small>{latestChanges(item)[0]?.title ?? "等待可比较的历史快照"}</small></span>
                  <VitalityBadge value={item.report?.vitality ?? item.report?.investorSignals?.vitality} />
                  <span>{trackingLabels[item.state]}<small><WatchSchedule entry={item} /></small></span>
                </button>
              </li>
            ))}
          </ul> : <p className={statusText}>当前指标下没有符合条件的盯盘项目。</p>
        )}

        {mode === "diligence" && inputMode === "single" && !entry && !seed && !query.trim() && backendOnline && <DiligenceExamples examples={examples} />}
        {picked && backendOnline && (
          <div hidden={batchMode} className="space-y-5">
            {picked.report ? <DiligenceReportView key={picked.id} report={picked.report}
              tracking={<FollowUpSelect entry={picked} onChange={state => void patch({ state })} disabled={saving || running} />} />
              : <div className="executive-card decision-topline">
                <div><h3>{picked.title}</h3><p className={statusText}>此项目暂无尽调底稿。</p></div>
                <FollowUpSelect entry={picked} onChange={state => void patch({ state })} disabled={saving || running} />
              </div>}
            <div className="executive-card space-y-3">
              {mode === "watchlist" && <button type="button" className={workspaceButton}
                onClick={() => onOpenDiligence(picked.id, picked.query)}>打开尽调底稿</button>}
              <EntryTracking key={picked.id} entry={picked} onPatch={patch} busy={saving || running}
                canExport={mode === "watchlist" || reportCurrent} />
            </div>
            {mode === "watchlist" && (
              <section aria-label="快照异动" className="executive-card">
                <div className="executive-section-heading">
                  <h3>快照异动</h3>
                  <span>上次成功核验 <WorkspaceMoment value={picked.lastCheckedAt} /></span>
                </div>
                {picked.changes.length ? <div className="divide-y divide-[var(--pv-border)]">
                  {latestChanges(picked).map((change, index) => <ChangeComparison key={index} change={change} project={picked.title} />)}
                </div> : <p className={statusText}>至少积累两次可比较的观测后才会显示变化。</p>}
              </section>
            )}
          </div>
        )}
      </div>
    </main>
  );
}
