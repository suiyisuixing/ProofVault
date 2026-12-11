import { useEffect, useState } from "react";
import {
  exportDiligenceBrief, exportDiligenceMemo, fetchDiligenceExamples, fetchWatchlist, fetchWorkspaceProject,
  patchWorkspaceTracking, refreshWatchlist, runDiligence
} from "../services/apiClient";
import type { DiligenceReport, TrackingPatch, TrackingState, WorkspaceChange, WorkspaceEntry } from "../types/workspace";
import { compareValue, latestChanges, orderWatchlist, trackingLabels } from "../workspaceReading";
import { vitalityLabel } from "../researchReading";
import { BatchDiligenceView } from "./BatchDiligenceView";
import {
  DiligenceReportView, SnapshotDownload, WorkspaceTime, workspaceButton, workspaceField, workspacePrimary
} from "./DiligenceReportView";

type Mode = "diligence" | "watchlist";
const passOptions = ["工程证据不足", "赛后停更", "成熟机构竞品覆盖"];
const statusText = "text-sm text-[var(--pv-text-secondary)]";
const alertText = "text-sm text-[var(--pv-stale-fg)]";

function errorText(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

function EntryTracking({ entry, onPatch, busy }: {
  entry: WorkspaceEntry; onPatch: (patch: TrackingPatch) => Promise<boolean>; busy: boolean;
}) {
  const [state, setState] = useState<TrackingState>(entry.state);
  const [notes, setNotes] = useState(entry.notes);
  const [reasons, setReasons] = useState(entry.passReasons);
  const [custom, setCustom] = useState("");
  const [interval, setIntervalHours] = useState(entry.intervalHours);
  const [includeNotes, setIncludeNotes] = useState(false);
  const [exporting, setExporting] = useState<"html" | "markdown" | null>(null);
  const [exportError, setExportError] = useState("");
  const [saved, setSaved] = useState(false);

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
    if (await onPatch({ state, notes, passReasons: nextReasons, intervalHours: interval })) {
      setReasons(nextReasons);
      if (pendingReason) setCustom("");
      setSaved(true);
    }
  }

  async function exportMemo(format: "html" | "markdown") {
    setExporting(format);
    setExportError("");
    try {
      if (format === "html") await exportDiligenceBrief("project", entry.id);
      else await exportDiligenceMemo(entry.id, includeNotes);
    } catch (error) {
      setExportError(errorText(error, "尽调底稿导出失败。"));
    } finally {
      setExporting(null);
    }
  }

  return (
    <section aria-label="项目盯盘和跟进" className="space-y-3 border-b border-[var(--pv-border)] pb-4">
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className={workspaceButton} disabled={busy}
          onClick={() => void onPatch({ watching: !entry.watching })}
          aria-pressed={entry.watching}
        >{entry.watching ? "移出盯盘池" : "加入盯盘池"}</button>
        {entry.report && (
          <>
            <button type="button" className={workspaceButton} disabled={Boolean(exporting)} onClick={() => void exportMemo("html")}>
              {exporting === "html" ? "正在生成…" : "导出调查简报 .html"}
            </button>
            <button type="button" className={workspaceButton} disabled={Boolean(exporting)} onClick={() => void exportMemo("markdown")}>
              {exporting === "markdown" ? "正在导出…" : "导出尽调底稿 .md"}
            </button>
            <label className="inline-flex items-center gap-1.5 text-xs text-[var(--pv-text-secondary)]">
              <input type="checkbox" checked={includeNotes} onChange={event => setIncludeNotes(event.target.checked)} />
              Markdown 附带私人笔记
            </label>
          </>
        )}
      </div>
      {exportError && <p role="alert" className={alertText}>{exportError}</p>}
      <details>
        <summary className="w-fit cursor-pointer rounded text-sm font-semibold text-[var(--pv-link)] focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)]">
          跟进与笔记 <span className="font-normal text-[var(--pv-text-secondary)]">· {trackingLabels[entry.state]}</span>
        </summary>
        <form onSubmit={event => void saveTracking(event)} className="mt-3 space-y-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="grid gap-1 text-xs text-[var(--pv-text-secondary)]">跟进状态
              <select value={state} className={workspaceField} disabled={busy} onChange={event => {
                setState(event.target.value as TrackingState);
                setSaved(false);
              }}>
                {Object.entries(trackingLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label className="grid gap-1 text-xs text-[var(--pv-text-secondary)]">自动复测间隔
              <select value={interval} className={workspaceField} disabled={busy} onChange={event => {
                setIntervalHours(Number(event.target.value));
                setSaved(false);
              }}>
                {!([0, 6, 12, 24, 48, 72, 168].includes(interval)) && <option value={interval}>{interval} 小时</option>}
                <option value={0}>仅手工复测</option>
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
            <textarea value={notes} onChange={event => { setNotes(event.target.value); setSaved(false); }} rows={3} maxLength={14000}
              disabled={busy} className={workspaceField + " w-full resize-y"} />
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

export function ChangeComparison({ change }: { change: WorkspaceChange }) {
  const windowLabel = { previous: "上次观测", "7d": "7 天窗口", "30d": "30 天窗口" }[change.window] || change.window;
  return (
    <details className="py-3">
      <summary className="cursor-pointer space-x-2 break-words text-sm font-semibold text-[var(--pv-text)]">
        {change.title} <span className="text-xs font-normal text-[var(--pv-text-secondary)]"><WorkspaceTime value={change.observedAt} />{windowLabel ? " · " + windowLabel : ""}</span>
      </summary>
      {change.detail && <p className={statusText + " mt-2 break-words"}>{change.detail}</p>}
      <div className="mt-3 grid gap-2 sm:grid-cols-2">
        {[
          { label: "对比快照", value: change.previousValue, sha256: change.beforeSha256, stamp: change.previousObservedAt || change.beforeObservedAt },
          { label: "本次快照", value: change.currentValue, sha256: change.afterSha256, stamp: change.afterObservedAt || change.observedAt }
        ].map(side => (
          <div key={side.label} className="min-w-0 space-y-2 rounded-lg border border-[var(--pv-border)] bg-[var(--pv-surface-subtle)] p-3">
            <div className="flex flex-wrap items-baseline justify-between gap-1 text-xs text-[var(--pv-text-secondary)]">
              <span>{side.label}</span><WorkspaceTime value={side.stamp} />
            </div>
            <p className="whitespace-pre-wrap break-words text-sm tabular-nums">{compareValue(side.value)}</p>
            <SnapshotDownload sha256={side.sha256} label={side.label + "原文"} />
          </div>
        ))}
      </div>
      {change.textDiff && <pre className="mt-3 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-[var(--pv-border)] p-3 text-xs leading-relaxed">{change.textDiff}</pre>}
    </details>
  );
}

interface Props {
  mode: Mode;
  backendOnline: boolean;
  seed: { id?: string; query?: string } | null;
  onOpenDiligence: (id: string, query: string) => void;
}

export function DiligenceExamples({ examples }: { examples: DiligenceReport[] }) {
  if (!examples.length) return null;
  return (
    <section aria-labelledby="diligence-examples" className="space-y-3 border-t border-[var(--pv-border)] pt-5">
      <h3 id="diligence-examples" className="text-base font-bold">真实尽调范例</h3>
      {examples.map(report => (
        <details key={report.key} className="rounded-xl border border-[var(--pv-border)] bg-[var(--pv-surface)] px-4 py-3 sm:px-5">
          <summary className="cursor-pointer space-y-1 text-sm focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)]">
            <span className="font-semibold">{report.title}</span>
            <span className="block text-xs text-[var(--pv-text-secondary)]">
              {[report.awardEvent, report.awardTier, vitalityLabel(report.vitality)].filter(Boolean).join(" · ")}
            </span>
            <span className="block text-xs text-[var(--pv-text-secondary)]">
              实测快照 <WorkspaceTime value={report.capturedAt} />
            </span>
          </summary>
          <div className="mt-4 border-t border-[var(--pv-border)] pt-4"><DiligenceReportView report={report} /></div>
        </details>
      ))}
    </section>
  );
}

export function WorkspaceView({ mode, backendOnline, seed, onOpenDiligence }: Props) {
  const [inputMode, setInputMode] = useState<"single" | "batch">("single");
  const [examples, setExamples] = useState<DiligenceReport[]>([]);
  const [query, setQuery] = useState(seed?.query ?? "");
  const [entry, setEntry] = useState<WorkspaceEntry | null>(null);
  const [watchlist, setWatchlist] = useState<WorkspaceEntry[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [refreshErrors, setRefreshErrors] = useState<{ id: string; detail: string }[]>([]);
  const picked = mode === "watchlist" ? watchlist.find(item => item.id === selectedId) : entry;

  useEffect(() => {
    if (mode === "diligence" && seed) setInputMode("single");
  }, [mode, seed]);

  useEffect(() => {
    if (!backendOnline || mode !== "diligence") return;
    const controller = new AbortController();
    fetchDiligenceExamples(controller.signal).then(result => {
      if (!controller.signal.aborted) setExamples(result.items);
    }).catch(() => undefined);
    return () => controller.abort();
  }, [backendOnline, mode]);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    setRefreshErrors([]);
    if (mode === "diligence") {
      setQuery(seed?.query ?? "");
      setEntry(null);
    }
    if (!backendOnline || (mode === "diligence" && !seed?.id)) {
      setLoading(false);
      return;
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
        }
      }).catch(failed).finally(done);
    }
    return () => controller.abort();
  }, [backendOnline, mode, seed?.id, seed?.query]);

  async function investigate(event: React.FormEvent) {
    event.preventDefault();
    const value = query.trim();
    if (!value || running || saving) return;
    setRunning(true);
    setError("");
    try {
      const id = entry && value === entry.query ? entry.id : undefined;
      const result = await runDiligence(value, id);
      setEntry(result);
      setQuery(result.query || value);
    } catch (failure) {
      setError(errorText(failure, "尽调运行失败，请检查项目输入后重试。"));
    } finally {
      setRunning(false);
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
        if (!result.watching) setSelectedId(orderWatchlist(next)[0]?.id ?? "");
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
    <main aria-labelledby="workspace-heading" className="min-h-0 min-w-0 flex-1 overflow-y-auto px-4 py-5 sm:px-8 sm:py-7">
      <div className="mx-auto max-w-5xl space-y-5">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="workspace-heading" className="text-xl font-bold tracking-tight sm:text-2xl">{mode === "diligence" ? "项目与名单穿透尽调" : "盯盘与异动台"}</h2>
          {mode === "watchlist" && <button type="button" className={workspacePrimary}
            disabled={!backendOnline || loading || running || saving || !watchlist.length}
            onClick={() => void refreshAll()}>{running ? "正在复测…" : "批量复测盯盘池"}</button>}
        </header>
        {mode === "diligence" && <div aria-label="尽调输入方式" className="flex flex-wrap gap-2">
          {([
            ["single", "单项目尽调"], ["batch", "获奖名单批量尽调"]
          ] as const).map(([value, label]) => (
            <button key={value} type="button" aria-pressed={inputMode === value}
              className={inputMode === value ? workspacePrimary : workspaceButton}
              onClick={() => setInputMode(value)}>{label}</button>
          ))}
        </div>}
        {mode === "diligence" && inputMode === "batch" && <BatchDiligenceView backendOnline={backendOnline} />}
        {mode === "diligence" && inputMode === "single" && (
          <form role="search" aria-label="输入尽调目标" className="grid gap-2 border-b border-[var(--pv-border)] pb-4 sm:grid-cols-[minmax(0,1fr)_auto]" onSubmit={event => void investigate(event)}>
            <input type="search" aria-label="仓库、论文或获奖项目" placeholder="GitHub / Gitee、arXiv、Devpost 链接或获奖作品名"
              value={query} onChange={event => setQuery(event.target.value)} maxLength={500}
              className={workspaceField + " w-full min-w-0"} />
            <button type="submit" className={workspacePrimary} disabled={!backendOnline || loading || running || saving || !query.trim()}>
              {running ? "正在核验来源…" : entry?.report && query.trim() === entry.query ? "复查项目" : "开始尽调"}
            </button>
          </form>
        )}
        {!backendOnline && <p role="status" className={statusText}>连接本地引擎后可使用此功能。</p>}
        {loading && <p role="status" className={statusText}>正在读取本地记录…</p>}
        {running && <p role="status" className={statusText}>正在抓取原文并校验证据…</p>}
        {error && <p role="alert" className={alertText}>{error}</p>}
        {refreshErrors.length > 0 && (
          <ul role="status" className="space-y-1 text-sm text-[var(--pv-stale-fg)]">
            {refreshErrors.map(error => <li key={error.id}>{watchlist.find(item => item.id === error.id)?.title ?? error.id} · {error.detail}</li>)}
          </ul>
        )}

        {mode === "watchlist" && backendOnline && !loading && !error && !watchlist.length && (
          <p className={statusText}>盯盘池暂无项目。在尽调台或档案项目中，选择「加入盯盘池」。</p>
        )}
        {mode === "watchlist" && watchlist.length > 0 && (
          <ul aria-label="盯盘池项目" className="divide-y divide-[var(--pv-border)] border-y border-[var(--pv-border)]">
            {orderWatchlist(watchlist).map(item => (
              <li key={item.id}>
                <button type="button" className={"flex w-full flex-wrap items-baseline justify-between gap-x-3 gap-y-1 rounded-md px-2 py-2.5 text-start text-sm focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)] " +
                  (selectedId === item.id ? "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)]" : "hover:bg-[var(--pv-surface-subtle)]")}
                  aria-pressed={selectedId === item.id} onClick={() => setSelectedId(item.id)}>
                  <span className="min-w-0 break-words font-semibold">{item.title}</span>
                  <span className="text-xs">{latestChanges(item)[0]?.title ?? "等待可比较的历史快照"}</span>
                </button>
              </li>
            ))}
          </ul>
        )}

        {mode === "diligence" && inputMode === "single" && !entry?.report && backendOnline && <DiligenceExamples examples={examples} />}
        {picked && backendOnline && (mode === "watchlist" || inputMode === "single") && (
          <article aria-label={picked.title} className="space-y-5">
            {(mode === "watchlist" || !picked.report) && (
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h3 className="break-words text-lg font-bold">{picked.title}</h3>
                {mode === "watchlist" && (
                  <button type="button" className={workspaceButton} onClick={() => onOpenDiligence(picked.id, picked.query)}>打开尽调底稿</button>
                )}
              </div>
            )}
            <EntryTracking key={picked.id} entry={picked} onPatch={patch} busy={saving || running} />
            {mode === "watchlist" && (
              <section aria-label="快照异动" className="space-y-2">
                <p className="text-xs text-[var(--pv-text-secondary)]">
                  上次复测 <WorkspaceTime value={picked.lastCheckedAt} /> · 下次复测 <WorkspaceTime value={picked.nextCheckAt} />
                </p>
                {picked.changes.length ? <div className="divide-y divide-[var(--pv-border)] border-y border-[var(--pv-border)]">
                  {latestChanges(picked).map((change, index) => <ChangeComparison key={index} change={change} />)}
                </div> : <p className={statusText}>暂无异动。至少积累两次可比较的观测后才会显示变化。</p>}
              </section>
            )}
            {mode === "diligence" && picked.report && <DiligenceReportView report={picked.report} />}
            {mode === "diligence" && !picked.report && <p className={statusText}>此项目暂无尽调底稿，开始尽调可采集原文证据。</p>}
          </article>
        )}
      </div>
    </main>
  );
}
