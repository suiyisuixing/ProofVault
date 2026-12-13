import { Fragment, useEffect, useRef, useState, type FormEvent } from "react";
import { isRecentMajorChange } from "../executiveReading";
import { exportDiligenceBrief, fetchBatchDiligence, fetchBatchHistory, fetchWatchlist,
  patchWorkspaceTracking, retryBatchDiligence, runBatchDiligence } from "../services/apiClient";
import type { BatchDiligence, BatchHistoryItem, BatchRetry, TrackingState, WorkspaceEntry } from "../types/workspace";
import { trackingLabels } from "../workspaceReading";
import { anchorLabel } from "../researchReading";
import { AuditEvidenceDrawer, auditDecision, claimLabels, type AuditDrawerRequest, type AuditEvidence } from "./AuditEvidenceDrawer";
import { businessLink, businessText, EvidenceBadge, evidenceCount, VitalityBadge } from "./ExecutiveEvidence";
import { IconChevronDown } from "./Icons";
import {
  DiligenceReportView, WorkspaceLink, workspaceButton, workspaceField, workspacePrimary
} from "./DiligenceReportView";

const inputTypes = ["xlsx", "csv", "pdf"];
const subtle = "text-sm text-[var(--pv-text-secondary)]";
const tableCell = "px-3 py-3 align-top";
const trackLabels = { software: "软件 / 数字技术", other: "其他学科", unknown: "赛道待核验" };

function encodeFile(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("无法读取名单文件，请重新选择。"));
    reader.onload = () => {
      const encoded = typeof reader.result === "string" && reader.result.split(",", 2)[1];
      if (!encoded) return reject(new Error("名单文件为空。"));
      resolve(encoded);
    };
    reader.readAsDataURL(file);
  });
}

function BatchTime({ value }: { value: string }) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? <span>时间待核验</span>
    : <time dateTime={value} title={date.toISOString()}>{date.toLocaleString("zh-CN", { hour12: false })}</time>;
}

type BatchRow = BatchDiligence["rows"][number];
export type BatchFilter = "all" | "award" | "active" | "review" | "unknown" | "major";

function repositoryKey(value?: string) {
  return businessLink(value)?.replace(/[?#].*|\/$/g, "").toLowerCase() ?? "";
}

function hasCurrentProject(row: BatchRow) {
  if (row.softwareTrack !== "software" || row.disposition === "duplicate" || row.disposition === "excluded") return false;
  // A legacy batch may omit both fields. An explicit null report invalidates a previous binding.
  return row.checkStatus === undefined ? row.report !== null : row.checkStatus === "complete" && !!row.report;
}

function followUpId(row: BatchRow) {
  return hasCurrentProject(row) && row.trackingState ? row.projectId : undefined;
}

function discoveryTitle(report: BatchRow["report"]) {
  const tier = report?.awardStatus === "unverified" ? undefined : report?.awardTier;
  return ["独立发现", businessText(report?.awardEvent), businessText(tier)].filter(Boolean).join(" · ");
}

function rowActivity(row: BatchRow) {
  const verdict = row.activityClaim?.verdict;
  if (!hasCurrentProject(row) || row.awardClaim?.verdict !== "match" || !verdict) return undefined;
  if (verdict === "match") return row.status;
  if (verdict === "insufficient") {
    // Preserve the observed timing limitation without upgrading an unsupported claim.
    switch (row.status) {
      case "same_day_timing_unknown":
      case "recent_activity_award_date_unknown":
      case "no_public_repo_found":
      case "pre_award_only_stalled":
        return row.status;
    }
  }
  return undefined;
}

function RowDecision({ row, compact = false }: { row: BatchRow; compact?: boolean }) {
  const verdict = row.awardClaim?.verdict;
  const status = rowActivity(row);
  const reason = row.error || (row.checkStatus === "complete" && row.awardClaim?.reason) ||
    row.checkReason || row.awardClaim?.reason;
  const activity = row.activityClaim;
  return <>
    <span className="executive-chip" data-tone={verdict === "match" ? "positive" : "review"}>
      奖项 · {verdict ? claimLabels[verdict] : "旧版待复核"}
    </span>
    {!compact && reason && <p className="mt-1 text-xs text-[var(--pv-text-secondary)]">{businessText(reason)}</p>}
    {status ? <div className="mt-1"><VitalityBadge value={status} /></div>
      : hasCurrentProject(row) && activity && activity.verdict !== "match" && <div className="mt-1">
        <span className="executive-chip" data-tone="review">赛后活动 · {claimLabels[activity.verdict]}</span>
        {!compact && activity.reason && activity.reason !== reason &&
          <p className="mt-1 text-xs text-[var(--pv-text-secondary)]">{businessText(activity.reason)}</p>}
      </div>}
  </>;
}

export function batchFilterMatches(row: BatchRow, filter: BatchFilter, majorKeys: ReadonlySet<string>): boolean {
  if (filter === "all") return true;
  if (filter === "unknown") return row.softwareTrack === "unknown" && !["duplicate", "excluded"].includes(row.disposition ?? "");
  if (filter === "award") return hasCurrentProject(row) && row.awardClaim?.verdict === "match";
  if (filter === "review") return row.awaitingReview ?? (
    row.softwareTrack !== "other" && !["duplicate", "excluded"].includes(row.disposition ?? "") &&
    (row.awardClaim?.verdict !== "match" || !row.repositoryClaims?.some(claim => claim.verdict === "match"))
  );
  if (filter === "active") return rowActivity(row) === "recent_post_award_maintenance";
  if (!hasCurrentProject(row)) return false;
  return Boolean(row.projectId && majorKeys.has(row.projectId)) ||
    Boolean(row.report?.key && majorKeys.has(row.report.key)) ||
    (row.repositoryUrls ?? []).some(url => majorKeys.has(repositoryKey(url)));
}

function majorChangeKeys(items: WorkspaceEntry[]) {
  const keys = new Set<string>();
  for (const entry of items) {
    if (!entry.report || !entry.changes.some(change => isRecentMajorChange(change))) continue;
    keys.add(entry.id);
    keys.add(entry.report.key);
    const repository = entry.report.observedRepository ||
      (entry.report.kind === "repository" ? entry.report.url : "");
    const key = repositoryKey(repository);
    if (key) keys.add(key);
  }
  return keys;
}

function inputEvidence(batch: BatchDiligence, row?: BatchRow): AuditEvidence {
  return {
    url: "", label: batch.inputFilename || "获奖名单输入快照", kind: "附件",
    sha256: batch.inputSha256, mimeType: batch.inputMimeType, anchor: row?.anchor,
    quote: row && (row.originalText || [row.title, row.institution, row.award].filter(Boolean).join(" · ")),
    origin: "user",
    fetchedAt: batch.capturedAt
  };
}

function batchEvidence(batch: BatchDiligence, row: BatchRow): AuditDrawerRequest {
  const report = row.report;
  const sources = [inputEvidence(batch, row), ...(report?.evidence ?? [])];
  const decisions = [
    ...(row.awardClaim ? [auditDecision("award", row.awardClaim, "输入奖项", row.award || null)] : []),
    ...(row.repositoryClaims ?? []).map((claim, index) => auditDecision("repository-" + index, claim, "项目仓库归属")),
    ...(row.activityClaim ? [auditDecision("activity", row.activityClaim, "赛后开发活动")] : []),
    ...(report?.claims ?? []).map((claim, index) => auditDecision("discovery-" + index, claim,
      (claim.kind === "activity" ? discoveryTitle(report) : "独立发现") + " · " + (claim.label || claim.kind))),
  ];
  const proven = [row.awardClaim, ...row.repositoryClaims ?? [], row.activityClaim, ...report?.claims ?? []]
    .flatMap(claim => claim?.evidence ?? []);
  for (const proof of proven) {
    if (!sources.some(source => source.sha256 === proof.sha256 && source.url === proof.url &&
      (source.anchor || "") === (proof.anchor || ""))) sources.push(proof);
  }
  return {
    title: row.title,
    evidence: sources,
    claims: [
      { id: "list", label: "名单原文", value: row.originalText || row.award || "未填奖项",
        detail: row.checkReason || row.error, evidence: [batch.inputSha256], origin: "user",
        anchor: row.anchor, verdict: "unchecked" },
      ...decisions,
    ],
  };
}

function RowCorrection({ row, disabled, onCheck }: {
  row: BatchRow; disabled: boolean; onCheck: (input: Omit<Extract<BatchRetry, { mode: "row" }>, "mode" | "rowIndex">) => void;
}) {
  const [softwareTrack, setTrack] = useState(row.softwareTrack);
  const [sourceUrl, setSource] = useState("");
  const [repositoryUrl, setRepository] = useState("");
  return <form className="grid gap-3 sm:grid-cols-2" onSubmit={event => {
    event.preventDefault();
    onCheck({ softwareTrack, sourceUrl: sourceUrl.trim() || undefined, repositoryUrl: repositoryUrl.trim() || undefined });
  }}>
    <label className="grid gap-1 text-sm">
      项目分类
      <select className={workspaceField} value={softwareTrack} disabled={disabled}
        onChange={event => setTrack(event.target.value as BatchRow["softwareTrack"])}>
        {Object.entries(trackLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
    </label>
    <label className="grid gap-1 text-sm">
      官方来源（可选）
      <input type="url" className={workspaceField} disabled={disabled} value={sourceUrl}
        onChange={event => setSource(event.target.value)} />
    </label>
    <label className="grid gap-1 text-sm">
      候选仓库（可选）
      <input type="url" className={workspaceField} disabled={disabled} value={repositoryUrl}
        onChange={event => setRepository(event.target.value)} />
    </label>
    <button type="submit" className={workspaceButton + " self-end"} disabled={disabled}>重新核验此行</button>
  </form>;
}


export function BatchResults({ batch, backendOnline = true, busy = false, reused = false, onRetry, onReturn }: {
  batch: BatchDiligence; backendOnline?: boolean; busy?: boolean; reused?: boolean;
  onRetry?: (input: BatchRetry) => void; onReturn?: () => void;
}) {
  const [showAll, setShowAll] = useState(false);
  const [activeFilter, setActiveFilter] = useState<BatchFilter>("all");
  const [selected, setSelected] = useState<number | null>(null);
  const [audit, setAudit] = useState<AuditDrawerRequest | null>(null);
  const [majorKeys, setMajorKeys] = useState<ReadonlySet<string> | null>(null);
  const [tracking, setTracking] = useState<Record<string, TrackingState>>({});
  const [updating, setUpdating] = useState<ReadonlySet<string>>(new Set());
  const [trackingError, setTrackingError] = useState("");
  const [selectedProjects, setSelectedProjects] = useState<ReadonlySet<string>>(new Set());
  const [saving, setSaving] = useState(false);
  const [exportError, setExportError] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const expandedRow = useRef<HTMLTableRowElement>(null);
  const { totals } = batch;
  const noChanges = new Set<string>();
  const keys = majorKeys ?? noChanges;
  const metrics = [
    ["all", "独立项目", totals.independentProjects ?? "—", "与名单原始行分开计数"],
    ["award", "奖项匹配", totals.awardMatches ?? 0, "按名单声明计数"],
    ["active", "近期赛后维护", totals.recentMaintenance ?? 0, "有完整近期观测"],
    ["review", "待复核", totals.awaitingReview ?? totals.unresolved, "含证据不足、冲突与采集失败"],
    ["unknown", "分类未知", totals.unknown ?? batch.rows.filter(row => row.softwareTrack === "unknown").length, "可修正分类并复查"],
    ["major", "近 7 日重大异动", majorKeys === null ? "—" : batch.rows.filter(row => batchFilterMatches(row, "major", keys)).length,
      majorKeys === null ? "等待盯盘对照" : "来自本地盯盘历史"]
  ] as const;
  const rows = batch.rows.map((row, index) => ({ row, index }))
    .filter(({ row }) => (showAll || row.softwareTrack !== "other" || row.disposition === "duplicate") &&
      batchFilterMatches(row, activeFilter, keys));
  const trackableIds = new Set(batch.rows.map(followUpId).filter(Boolean));
  const selectedIds = [...selectedProjects].filter(id => trackableIds.has(id));

  useEffect(() => {
    heading.current?.scrollIntoView({ block: "start" });
  }, [batch.id, reused]);

  useEffect(() => {
    expandedRow.current?.scrollIntoView({ block: "start", inline: "nearest" });
  }, [selected]);

  useEffect(() => {
    if (!backendOnline) return;
    const controller = new AbortController();
    fetchWatchlist(controller.signal).then(({ items }) => {
      if (!controller.signal.aborted) setMajorKeys(majorChangeKeys(items));
    }).catch(() => undefined);
    return () => controller.abort();
  }, [backendOnline, batch.id]);

  async function saveBrief() {
    setSaving(true);
    setExportError("");
    try {
      await exportDiligenceBrief("batch", batch.id);
    } catch (failure) {
      setExportError(failure instanceof Error ? failure.message : "无法保存调查简报。");
    } finally {
      setSaving(false);
    }
  }

  async function saveFollowUp(projectId: string, state: TrackingState) {
    if (busy || !backendOnline || !trackableIds.has(projectId)) return;
    setTrackingError("");
    setUpdating(previous => new Set([...previous, projectId]));
    try {
      const saved = await patchWorkspaceTracking(projectId, { state });
      setTracking(previous => ({ ...previous, [projectId]: saved.state }));
    } catch {
      setTrackingError("跟进状态保存失败，请重试。");
    } finally {
      setUpdating(previous => {
        const next = new Set(previous);
        next.delete(projectId);
        return next;
      });
    }
  }

  return (
    <section aria-labelledby="batch-result-heading" className="space-y-4">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-3">
            <h3 ref={heading} id="batch-result-heading" className="scroll-mt-5 text-xl font-bold">名单穿透核验总表</h3>
            {onReturn && <button type="button" className="text-sm font-semibold text-[var(--pv-link)] hover:underline"
              onClick={onReturn}>返回导入</button>}
          </div>
          <p className={subtle}>
            {reused && <span role="status">已复用历史结果 · 原核验时间 </span>}
            {!reused && (batch.parentId ? "复查时间 " : "核验时间 ")}
            <BatchTime value={batch.completedAt || batch.capturedAt} /> · 名单 {totals.total} 行 · 确认独立仓库 {totals.verifiedRepositories} 个
          </p>
          {(totals.valid !== totals.total || totals.duplicate || totals.excluded || totals.awardConflicts) ?
            <p className={subtle}>有效 {totals.valid ?? "—"} 行 · 重复 {totals.duplicate ?? "—"} 行 · 排除 {totals.excluded ?? "—"} 行 · 奖项冲突 {totals.awardConflicts ?? 0} 行</p> : null}
          {totals.independentProjects != null && <p className={subtle}>
            赛后有开发记录 {totals.postAwardActive} 项 · 仅见赛前或获奖时活动 {totals.stalled} 项
          </p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {onRetry && <>
            {Boolean(totals.failed) && <button type="button" className={workspaceButton} disabled={busy || !backendOnline}
              onClick={() => onRetry({ mode: "failed" })}>仅重试失败项</button>}
            <button type="button" className={workspaceButton} disabled={busy || !backendOnline}
              onClick={() => onRetry({ mode: "all" })}>重新核验全部</button>
          </>}
          <button type="button" className={workspacePrimary} disabled={saving || busy || !backendOnline} onClick={() => void saveBrief()}>
            {saving ? "正在生成…" : "导出批量简报"}
          </button>
        </div>
      </header>
      {Boolean(totals.failed) && <p role="status" className={subtle}>任务已结束。{totals.failed} 行采集失败。</p>}
      {exportError && <p role="alert" className="text-sm text-[var(--pv-stale-fg)]">{exportError}</p>}
      {trackingError && <p role="alert" className="text-sm text-[var(--pv-stale-fg)]">{trackingError}</p>}
      <div role="group" aria-label="名单核验指标" className="executive-kpis batch-kpis">
        {metrics.map(([key, label, value, detail]) => <button key={key} type="button" className="executive-kpi"
          aria-pressed={activeFilter === key} onClick={() => { setActiveFilter(activeFilter === key ? "all" : key); setSelected(null); }}>
          <span>{label}</span>
          <strong>{value}</strong>
          <small>{detail}</small>
        </button>)}
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <span role="status" className={subtle}>显示 {rows.length} / {batch.rows.length} 行</span>
        {activeFilter !== "all" && <button type="button" className="text-sm font-semibold text-[var(--pv-link)] hover:underline"
          onClick={() => { setActiveFilter("all"); setSelected(null); }}>清除筛选</button>}
        {batch.rows.some(row => row.softwareTrack === "other" && row.disposition !== "duplicate") && <label className="inline-flex items-center gap-2 text-sm">
          <input type="checkbox" checked={showAll} onChange={event => { setShowAll(event.target.checked); setSelected(null); }} />
          显示全学科原始记录
        </label>}
        {selectedIds.length > 0 && <button type="button" className={workspaceButton}
          disabled={busy || !backendOnline || updating.size > 0}
          onClick={() => void Promise.all(selectedIds.map(id => saveFollowUp(id, "watching")))}>
          将所选 {selectedIds.length} 个项目加入盯盘池
        </button>}
        <button type="button" className={workspaceButton + " ml-auto"} aria-haspopup="dialog" onClick={() => setAudit({
          title: "获奖名单原件", evidence: [inputEvidence(batch)], focusEvidence: batch.inputSha256,
          initialTab: "sources"
        })}>核验名单原件</button>
      </div>
      {rows.length ? <div className="executive-card overflow-x-auto">
        <table aria-label="名单穿透核验总表" className="batch-report w-full min-w-[43rem] text-left text-sm">
          <thead className="bg-[var(--pv-surface-subtle)] text-xs text-[var(--pv-text-secondary)]">
            <tr>
              <th scope="col" className={tableCell}>项目 / 团队</th>
              <th scope="col" className={tableCell}>赛道与奖级</th>
              <th scope="col" className={tableCell}>核验结论</th>
              <th scope="col" className={tableCell}>证据</th>
              <th scope="col" className={tableCell}>跟进状态</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--pv-border)]">
            {rows.map(({ row, index }) => {
              const details = batchEvidence(batch, row);
              const repositories = row.repositoryClaims?.filter(claim => claim.verdict === "match")
                .map(claim => businessLink(claim.value)).filter(Boolean) ?? [];
              const projectId = followUpId(row);
              const trackingState = projectId && (tracking[projectId] ?? row.trackingState);
              const expanded = selected === index;
              return <Fragment key={index}>
              <tr ref={expanded ? expandedRow : undefined} className={expanded ? "scroll-mt-10 bg-[var(--pv-surface-subtle)]" : ""}>
                <td className={tableCell}>
                  <button type="button" aria-expanded={expanded} aria-controls={expanded ? "batch-row-proof" : undefined}
                    className="inline-flex items-baseline gap-1 text-start font-semibold text-[var(--pv-link)] hover:underline"
                    onClick={() => setSelected(expanded ? null : index)}>
                    <IconChevronDown className={`h-3.5 w-3.5 shrink-0 self-start mt-1 ${expanded ? "" : "-rotate-90"}`} />
                    {businessText(row.title)}
                  </button>
                  {row.institution && <p className="mt-1 text-xs text-[var(--pv-text-secondary)]">{businessText(row.institution)}</p>}
                </td>
                <td className={tableCell}>
                  <p>{businessText(row.award) || "未填奖项"}</p>
                  <p className="mt-1 text-xs text-[var(--pv-text-secondary)]">{trackLabels[row.softwareTrack] ?? trackLabels.unknown}</p>
                  {row.anchor && <p className="mt-1 break-words text-xs text-[var(--pv-text-secondary)]">{anchorLabel(row.anchor)}</p>}
                </td>
                <td className={tableCell}>
                  <RowDecision row={row} compact={expanded} />
                  {row.disposition === "duplicate" && <p className={subtle}>重复行</p>}
                  {row.disposition === "excluded" && <p className={subtle}>已排除</p>}
                  {row.checkedAt && <p className="text-xs text-[var(--pv-text-secondary)]">判定 <BatchTime value={row.checkedAt} /></p>}
                  {repositories.map(repo => <div key={repo} className="mt-2"><WorkspaceLink value={repo}>已确认项目仓库</WorkspaceLink></div>)}
                  {!repositories.length && row.repositoryClaims?.some(claim => claim.value) &&
                    <p className="mt-1 text-xs text-[var(--pv-text-secondary)]">仓库归属待复核</p>}
                </td>
                <td className={tableCell}>
                  <EvidenceBadge count={evidenceCount(details.evidence ?? [])}
                    onClick={() => setAudit({ ...details, initialTab: "claims" })} />
                </td>
                <td className={tableCell}>
                  {projectId && trackingState ? <div className="flex flex-wrap gap-2">
                    <input type="checkbox" aria-label={"选择 " + businessText(row.title) + " 加入盯盘池"}
                      disabled={busy || !backendOnline} checked={selectedProjects.has(projectId)} onChange={event => {
                        const checked = event.target.checked;
                        setSelectedProjects(previous => {
                          const next = new Set(previous);
                          if (checked) next.add(projectId); else next.delete(projectId);
                          return next;
                        });
                      }} />
                    <label className="decision-follow-up">
                    <select aria-label={businessText(row.title) + " 跟进状态"} value={trackingState}
                      disabled={busy || !backendOnline || updating.has(projectId)}
                      onChange={event => void saveFollowUp(projectId, event.target.value as TrackingState)}>
                      {trackingState === "unread" && <option value="unread">{trackingLabels.unread}</option>}
                      {(["review", "watching", "contacted", "pass"] as const).map(option =>
                        <option key={option} value={option}>{trackingLabels[option]}</option>)}
                    </select>
                  </label></div> : <span className={subtle}>暂无跟进记录</span>}
                </td>
              </tr>
              {expanded && <tr role="presentation"><td role="presentation" colSpan={5} className="bg-[var(--pv-surface-subtle)] p-3">
                <section id="batch-row-proof" aria-label="项目核验结论" className="space-y-3">
                  {row.originalText && <p className={subtle}>名单原文 · {row.originalText}</p>}
                  <div><RowDecision row={row} /></div>
                  {Boolean(row.links?.length) && <ul className="space-y-1 text-sm">{row.links?.map(link =>
                    <li key={link.url}><WorkspaceLink value={link.url}>{link.kind} · {link.url}</WorkspaceLink> · {link.reason}</li>)}</ul>}
                  {onRetry && row.disposition !== "duplicate" && row.disposition !== "excluded" &&
                    <RowCorrection row={row} disabled={busy || !backendOnline}
                      onCheck={update => onRetry({ mode: "row", rowIndex: index, ...update })} />}
                  {row.report && <section aria-label="独立发现" className="space-y-2">
                    <h4 className="font-bold" aria-label={discoveryTitle(row.report)}>独立发现</h4>
                    <DiligenceReportView report={row.report} />
                  </section>}
                </section>
              </td></tr>}
              </Fragment>;
            })}
          </tbody>
        </table>
      </div> : <p className={subtle} role="status">
        {activeFilter === "major" && majorKeys === null ? "暂无可用盯盘对照。" : "当前筛选暂无匹配项目。"}
      </p>}
      <AuditEvidenceDrawer request={audit} onClose={() => setAudit(null)} />
    </section>
  );
}

export function BatchDiligenceView({ backendOnline }: { backendOnline: boolean }) {
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [batch, setBatch] = useState<BatchDiligence | null>(null);
  const [history, setHistory] = useState<BatchHistoryItem[]>([]);
  const [historyError, setHistoryError] = useState("");
  const [reused, setReused] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  const inFlight = useRef(false);
  const activeBatchId = batch && batch.status !== "done" ? batch.id : undefined;
  const running = Boolean(activeBatchId) || pending;

  useEffect(() => {
    if (!backendOnline) return;
    const controller = new AbortController();
    fetchBatchHistory(controller.signal).then(result => {
      if (!controller.signal.aborted) {
        setHistory(result.items);
        setHistoryError("");
      }
    }).catch(() => {
      if (!controller.signal.aborted) setHistoryError("暂时无法读取批次历史。");
    });
    return () => controller.abort();
  }, [backendOnline, batch?.id, batch?.status]);

  useEffect(() => {
    if (!backendOnline || !activeBatchId) return;
    const controller = new AbortController();
    let next: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const result = await fetchBatchDiligence(activeBatchId!, controller.signal);
        if (controller.signal.aborted) return;
        setBatch(result);
        setError("");
        if (result.status === "done") return;
      } catch {
        if (controller.signal.aborted) return;
        setError("暂时无法读取核验进度，连接恢复后会自动读取。");
      }
      next = setTimeout(() => void poll(), 1500);
    }
    void poll();
    return () => { controller.abort(); clearTimeout(next); };
  }, [backendOnline, activeBatchId]);

  function selectFiles(files?: FileList | null) {
    setDragging(false);
    if (!files?.length || running) return;
    if (files.length > 1) return setError("每次核验一份名单，请选择一个文件。");
    const selected = files[0];
    if (!inputTypes.includes(selected.name.split(".").at(-1)?.toLowerCase() ?? "")) {
      return setError("请选择 .xlsx、.csv 或 .pdf 获奖名单。");
    }
    if (!selected.size || selected.size > 20 * 1024 * 1024) {
      return setError("请选择有内容且不超过 20 MiB 的文件。");
    }
    setError("");
    setFile(selected);
  }

  async function openBatch(request: () => Promise<BatchDiligence>, message: string, showReused = false) {
    if (!backendOnline || running || inFlight.current) return;
    inFlight.current = true;
    setError("");
    setPending(true);
    try {
      const result = await request();
      setReused(showReused && Boolean(result.reused));
      setBatch(result);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : message);
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!file && !text.trim()) return;
    return openBatch(async () => runBatchDiligence(file
      ? { filename: file.name, content: await encodeFile(file) } : { text: text.trim() }),
    "无法完成这批核验，请检查名单后重试。", true);
  }

  return (
    <div className="space-y-6">
      <form ref={form} className="executive-card scroll-mt-24 space-y-4" onSubmit={event => void submit(event)}>
        <div className="grid gap-4 sm:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
          <label className="grid content-start gap-2 text-sm font-semibold">
            粘贴获奖名单
            <textarea className={workspaceField + " min-h-32 w-full resize-y font-normal"} rows={4} disabled={running || Boolean(file)}
              placeholder="作品名 | 学校或团队 | 赛事与奖级 | 来源链接（可选）"
              aria-describedby="batch-official-help"
              value={text} onChange={event => setText(event.target.value)} />
            <span id="batch-official-help" className="text-xs font-normal text-[var(--pv-text-secondary)]">
              {file ? "本次只核验所选文件。移除文件后可继续粘贴。" : "每行一个项目，用 | 分列。第 4 列起可填公开来源或候选仓库。"}
            </span>
          </label>
          <div className="grid content-start gap-2" onDragOver={event => { event.preventDefault(); if (!running) setDragging(true); }}
            onDragLeave={() => setDragging(false)} onDrop={event => { event.preventDefault(); selectFiles(event.dataTransfer.files); }}>
            <p className="text-sm font-semibold">或导入名单文件</p>
            <label className={`grid min-h-32 cursor-pointer place-content-center gap-2 rounded-lg border border-dashed px-4 py-4 text-center focus-within:outline-2 focus-within:outline-[var(--pv-primary)] ${dragging ? "border-[var(--pv-primary)] bg-[var(--pv-primary-soft)]" : "border-[var(--pv-border-strong)] bg-[var(--pv-surface)]"}`}>
              <span className="break-all text-sm font-semibold text-[var(--pv-link)]">{file?.name ?? "拖入名单或点击选择"}</span>
              <span className="text-xs text-[var(--pv-text-secondary)]">.xlsx、.csv、.pdf · 最大 20 MiB</span>
              <input type="file" aria-label="选择获奖名单文件" className="sr-only" accept=".xlsx,.csv,.pdf" disabled={running}
                onChange={event => { selectFiles(event.target.files); event.target.value = ""; }} />
            </label>
            {file && <button type="button" disabled={running} onClick={() => setFile(null)}
              className="justify-self-start text-xs font-semibold text-[var(--pv-link)] hover:underline">移除文件</button>}
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <button type="submit" className={workspacePrimary} disabled={!backendOnline || running || !file && !text.trim()}>
            {running ? "正在核验名单…" : "开始批量穿透尽调"}
          </button>
          {history.length > 0 && <label className="flex min-w-0 items-center gap-2 text-sm">
            <span className="shrink-0">批次历史</span>
            <select className={workspaceField + " min-w-0 max-w-96"} value={batch?.id ?? ""} disabled={running}
              onChange={event => {
                const id = event.target.value;
                if (id) void openBatch(() => fetchBatchDiligence(id), "无法读取所选批次。");
              }}>
              <option value="">查看已保存的批次</option>
              {history.map(item => <option value={item.id} key={item.id}>
                {item.capturedAt ? new Date(item.capturedAt).toLocaleString("zh-CN") : "旧版日期未记录"} · {item.inputFilename || "粘贴名单"}
                {item.parentId ? " · 复查" : ""} · {item.id.slice(-8)}
              </option>)}
            </select>
          </label>}
        </div>
        {running && <p role="status" className={subtle}>
          {activeBatchId && batch ? `已处理 ${batch.processed} / ${batch.totalToCheck} 个目标项目` : "正在读取名单。"}
        </p>}
        {error && <p role="alert" className="text-sm text-[var(--pv-stale-fg)]">{error}</p>}
        {historyError && <p role="status" className={subtle}>{historyError}</p>}
      </form>
      {batch?.status === "done" && <BatchResults key={batch.id} batch={batch} backendOnline={backendOnline} busy={running} reused={reused}
        onReturn={() => form.current?.scrollIntoView({ block: "start" })}
        onRetry={input => void openBatch(() => retryBatchDiligence(batch.id, input), "无法启动复查。", true)} />}
    </div>
  );
}
