import { useCallback, useEffect, useRef, useState } from "react";
import type { ResearchItem, ResearchResponse, ResearchSourceState } from "../types/research";
import { exportResearchFile, fetchResearch, refreshResearch } from "../services/apiClient";
import {
  filterResearch, isResearchArticle, licenseLabels, researchDefaultFilters,
  type ResearchFilters, researchStatusLabels, vitalityLabels
} from "../researchReading";
import { IconChevronDown, IconDownload, IconExternal, IconRefresh } from "./Icons";
import { AuditEvidenceDrawer, type AuditClaim, type AuditDrawerRequest } from "./AuditEvidenceDrawer";
import { businessLink, businessText, EvidenceBadge, evidenceCount, LicenseBadge, VitalityBadge } from "./ExecutiveEvidence";
import { ArticleEvidenceDates, DisciplineToggle, ProjectEvidenceDates } from "./ProjectEvidenceDates";

const timeFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
const numericFormat = new Intl.NumberFormat("zh-CN");
const deltaFormat = new Intl.NumberFormat("zh-CN", { signDisplay: "exceptZero" });
const sourceLabels: Record<keyof ResearchResponse["sources"], string> = {
  official: "赛事官方来源",
  crawl4ai: "Crawl4AI",
  publicFeeds: "公开 RSS / Atom",
  wechatPublic: "公开微信公众号",
  wechatExporter: "本地公众号兼容服务",
  openCompetitions: "国内开源赛场",
  awardRepositories: "国内获奖仓反查"
};
const sourceStatusLabels: Record<string, string> = {
  online: "在线", ok: "在线", active: "在线", ready: "就绪", available: "就绪",
  offline: "离线", unauthenticated: "待扫码", waiting_login: "待扫码", needs_login: "待扫码",
  needs_auth: "待扫码", login_required: "待扫码", not_configured: "未配置",
  not_installed: "未安装", disabled: "未启用", idle: "待运行", degraded: "部分可用",
  pending: "待首次采集", empty: "本轮无结果", checking: "检查中", error: "检查失败", timeout: "超时"
};
function ResearchTime({ value, fallback }: { value: string; fallback?: string }) {
  const stamp = new Date(value);
  if (!value || !Number.isFinite(stamp.getTime())) return fallback ? <>{fallback}</> : null;
  return <time dateTime={value} className="tabular-nums">{timeFormat.format(stamp)}</time>;
}

function SourceState({ name, state }: { name: string; state: ResearchSourceState }) {
  const isReady = ["ready", "online", "ok", "available", "active"].includes(state.status);
  return (
    <div className="min-w-0 space-y-0.5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <div className="font-semibold text-[var(--pv-text)]">{name}</div>
        <span className={isReady ? "text-[var(--pv-verified-fg)]" : "text-[var(--pv-text-secondary)]"}>
          {sourceStatusLabels[state.status] ?? "待核验"}
        </span>
      </div>
      {state.updatedAt && <ResearchTime value={state.updatedAt} />}
      {state.detail && <p className="break-words">{state.detail}</p>}
      {!!state.feeds?.length && (
        <details className="mt-1">
          <summary className="cursor-pointer font-semibold text-[var(--pv-link)]">逐源状态</summary>
          <ul className="mt-2 space-y-1.5 border-l border-[var(--pv-border)] pl-2">
            {state.feeds.map(feed => (
              <li key={feed.url} title={feed.url} className="break-all">
                <span>{feed.url.replace(/^https?:\/\//, "")}</span>
                <span className="block tabular-nums">
                  {feed.detail || sourceStatusLabels[feed.status] || feed.status}
                  {feed.httpStatus !== null && " · HTTP " + feed.httpStatus}
                  {" · 可解析 " + feed.articles + " 篇 · " + (feed.elapsedMs / 1000).toFixed(1) + " 秒"}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

export function ResearchSourceDiagnostics({ sources }: { sources: ResearchResponse["sources"] }) {
  return <section aria-label="投研数据源状态" className="grid gap-3 text-xs text-[var(--pv-text-secondary)] sm:grid-cols-2 lg:grid-cols-3">
    {(Object.keys(sourceLabels) as (keyof ResearchResponse["sources"])[]).map(key => (
      <SourceState key={key} name={sourceLabels[key]} state={sources[key] ?? { status: "pending", updatedAt: "", detail: "" }} />
    ))}
  </section>;
}

const controlClass = "min-h-9 rounded-lg border border-[var(--pv-border)] bg-[var(--pv-surface)] px-2.5 py-1.5 text-sm text-[var(--pv-text)] focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)]";
const textButton = "inline-flex items-center justify-center gap-1.5 rounded-md text-sm font-semibold text-[var(--pv-link)] hover:underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)] disabled:cursor-wait disabled:opacity-60";

const snapshotReference = (proof: { sha256: string; url: string }) => proof.sha256 || proof.url;

function observedClaims(item: ResearchItem): AuditClaim[] {
  const claims: AuditClaim[] = [];
  const award = [item.event, item.tier].filter(Boolean).join(" · ");
  const notices = item.evidence.filter(proof => proof.kind === "notice" || proof.kind === "attachment")
    .map(snapshotReference);
  const telemetry = item.evidence.filter(proof => proof.kind === "repository").map(snapshotReference);
  const commitEvidence = item.signals.recentCommitEvidence ?? [];
  const covered = commitEvidence.length > 0 && commitEvidence.every(ref => telemetry.includes(ref));
  if (award || item.reportedCompetitionResult) {
    claims.push({ id: "award", label: "公开赛事结论", value: item.reportedCompetitionResult || award,
      detail: researchStatusLabels[item.status], verdict: "insufficient",
      evidence: notices });
  }
  if (item.signals.stars !== null) {
    claims.push({ id: "stars", label: "星标观测", value: item.signals.stars, evidence: telemetry,
      detail: item.signals.observation === "baseline" ? "首次观测基线，等待后续复测增量。" : undefined,
      verdict: "insufficient" });
  }
  for (const [id, label, value] of [
    ["commits", "近 30 日提交", item.signals.commitCount30d], ["weeks", "近 90 日有提交的周数", item.signals.activeWeeks90d]
  ] as const) {
    if (value !== null && value !== undefined) {
      claims.push({ id, label, value, evidence: commitEvidence, origin: "public_source",
        decidedAt: item.signals.observedAt, detail: id === "weeks" ? "默认分支。以观测时刻为终点，每 7 天为一段。" : "默认分支。以观测时刻为终点。",
        verdict: covered ? "match" : "insufficient" });
    }
  }
  for (const [id, label, value] of [
    ["delta-24", "24 小时星标变化", item.signals.delta24h], ["delta-7", "7 日星标变化", item.signals.delta7d]
  ] as const) {
    if (value !== null) claims.push({ id, label, value, evidence: telemetry, verdict: "insufficient" });
  }
  for (const [index, association] of item.associations.entries()) {
    const matching = item.evidence.filter(proof => proof.url === association.url).map(snapshotReference);
    claims.push({ id: "association-" + index, label: association.kind === "repository" ? "代码仓关联" : "路演关联",
      value: association.title || association.url, detail: association.reason, evidence: matching.length ? matching : [association.url],
      verdict: association.status === "verified" && matching.length ? "match" : "insufficient" });
  }
  return claims;
}

export function ResearchRecord({ item, onOpenProject, onOpenRepository }: {
  item: ResearchItem;
  onOpenProject: (id: string) => void;
  onOpenRepository?: (url: string) => void;
}) {
  const [audit, setAudit] = useState<AuditDrawerRequest | null>(null);
  const signals = item.signals;
  const article = isResearchArticle(item);
  const award = item.status !== "lead" ? [item.event, item.tier].filter(Boolean).join(" · ") : item.event;
  const metadata = article ? item.publisher : [item.publisher, award, item.edition, item.track, item.institution].filter(Boolean).join(" · ");
  const repository = item.associations.find(link => link.kind === "repository" && businessLink(link.url));
  const repositoryUrl = businessLink(repository?.url);
  const demoUrl = businessLink(item.associations.find(link => link.kind === "demo" && link.status === "verified")?.url);
  const awardUrl = item.status === "lead" ? undefined : businessLink(item.evidence.find(proof =>
    (proof.kind === "notice" || proof.kind === "attachment") && businessLink(proof.url))?.url);
  const articleUrl = item.status === "lead" ? businessLink(item.evidence.find(proof =>
    proof.kind !== "repository" && proof.kind !== "feed" && businessLink(proof.url))?.url) : undefined;
  const hasCandidate = item.associations.some(link => link.status === "candidate");

  function openAudit(focusClaim?: string) {
    const related = item.associations.filter(link => !item.evidence.some(proof => proof.url === link.url))
      .map(link => ({ url: link.url, kind: "项目关联", quote: link.reason,
        label: `${link.status === "verified" ? "已交叉核验" : "候选待核验"} · ${link.title || "公开资料"}` }));
    setAudit({ title: item.title, evidence: [...item.evidence, ...related], claims: observedClaims(item), focusClaim });
  }

  return (
    <article className="executive-card space-y-4 p-4 sm:p-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="break-words text-lg font-bold tracking-tight text-[var(--pv-text)]">{item.title}</h3>
          {metadata && <p className="mt-1 break-words text-sm text-[var(--pv-text-secondary)]">{businessText(metadata)}</p>}
        </div>
        <span className={`executive-chip ${item.status === "confirmed" ? "is-positive" : ""}`}>
          {article ? "资讯线索" : researchStatusLabels[item.status]}{item.status !== "lead" && item.tier && " · " + item.tier}
        </span>
      </header>
      <div className="flex flex-wrap items-center gap-2">
        {!article && <VitalityBadge value={signals.vitality} />}
        {!article && <LicenseBadge license={signals.license} review={signals.licenseReview} />}
        <EvidenceBadge count={evidenceCount(item.evidence)} onClick={() => openAudit()} />
      </div>
      {item.reportedCompetitionResult && item.status === "lead" && (
        <p className="text-sm text-[var(--pv-text-secondary)]">原文披露待核验 · {businessText(item.reportedCompetitionResult)}</p>
      )}
      {item.description && <p className="max-w-[74ch] break-words text-sm leading-relaxed text-[var(--pv-text-secondary)]">{businessText(item.description)}</p>}
      {article ? <ArticleEvidenceDates publishedAt={item.publishedAt} capturedAt={item.capturedAt} /> :
        <ProjectEvidenceDates awardDate={item.awardDate} eventDate={item.publishedAt}
        firstCapturedAt={item.capturedAt} latestActivityAt={signals.latestActivityAt}
        latestCommitAt={signals.latestCommitAt} latestReleaseAt={signals.latestReleaseAt}
        activityObservedAt={signals.observedAt} activityLimits={signals.activityLimits} />}
      {!article && (signals.stars !== null || !!signals.observedAt || Boolean(signals.activityLimits?.length)) &&
        <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1 border-t border-[var(--pv-border)] pt-3 text-xs text-[var(--pv-text-secondary)]">
          {signals.stars !== null && <button type="button" aria-haspopup="dialog" className="font-semibold text-[var(--pv-link)] hover:underline"
            onClick={() => openAudit("stars")}>星标 {numericFormat.format(signals.stars)}</button>}
          {signals.observation === "baseline" && <span>首次观测基线（待后续复测增量）</span>}
          {signals.observation === "history" && ([
            ["delta-24", "24 小时", signals.delta24h], ["delta-7", "7 天", signals.delta7d]
          ] as const).map(([id, label, value]) => value === null ? <span key={id}>{label} 待观测</span> :
            <button key={id} type="button" className="font-semibold text-[var(--pv-link)] hover:underline"
              onClick={() => openAudit(id)} aria-haspopup="dialog">{label} {deltaFormat.format(value)}</button>)}
          {!!signals.observedAt && ([
            ["commits", "近 30 日提交", signals.commitCount30d], ["weeks", "近 90 日有提交的周数", signals.activeWeeks90d]
          ] as const).map(([id, label, value]) => value === null || value === undefined
            ? <span key={id}>{label} 待观测</span>
            : <button key={id} type="button" aria-haspopup="dialog" className="font-semibold text-[var(--pv-link)] hover:underline"
                onClick={() => openAudit(id)}>{label} {numericFormat.format(value)}</button>)}
        </div>}
      <footer className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
        {repositoryUrl && (onOpenRepository ? <button type="button"
          className={textButton} onClick={() => onOpenRepository(repositoryUrl)}>代码仓尽调</button> :
          <a href={repositoryUrl} className={textButton} target="_blank" rel="noopener noreferrer">
            开源代码仓 <IconExternal />
          </a>)}
        {awardUrl && <a href={awardUrl} className={textButton} target="_blank" rel="noopener noreferrer">
          {item.status === "provisional" ? "赛事公示原文" : "赛事获奖公告"} <IconExternal />
        </a>}
        {articleUrl && <a href={articleUrl} className={textButton} target="_blank" rel="noopener noreferrer">
          文章原文 <IconExternal />
        </a>}
        {demoUrl && <a href={demoUrl} className={textButton} target="_blank" rel="noopener noreferrer">演示视频 <IconExternal /></a>}
        {item.projectId && <button type="button" onClick={() => onOpenProject(item.projectId)} className={textButton}>项目对账</button>}
        {hasCandidate && <span className="text-xs text-[var(--pv-text-secondary)]">候选待核实关联</span>}
      </footer>
      <AuditEvidenceDrawer request={audit} onClose={() => setAudit(null)} />
    </article>
  );
}

interface Props {
  backendOnline: boolean;
  refreshTrigger: number;
  project: { id: string; name: string } | null;
  onClearProject: () => void;
  onOpenProject: (id: string) => void;
  onOpenRepository?: (url: string) => void;
  onOpenSourceSettings?: () => void;
  onRefreshed: () => Promise<boolean>;
  showAllDisciplines?: boolean;
  onShowAllDisciplines?: (enabled: boolean) => void;
}

export function ResearchView({ backendOnline, refreshTrigger, project, onClearProject, onOpenProject, onOpenRepository, onOpenSourceSettings, onRefreshed,
  showAllDisciplines, onShowAllDisciplines }: Props) {
  const [results, setResults] = useState<ResearchResponse | null>(null);
  const [filters, setFilters] = useState<ResearchFilters>(researchDefaultFilters);
  const [operation, setOperation] = useState<"read" | "refresh" | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  const [error, setError] = useState("");
  const activeRequest = useRef<AbortController | null>(null);

  const load = useCallback(async (refresh = false) => {
    if (activeRequest.current) return;
    const controller = new AbortController();
    activeRequest.current = controller;
    setOperation(refresh ? "refresh" : "read");
    setError("");
    let readingPartial = false;
    let refreshSettled = false;
    const partialTimer = refresh ? window.setInterval(async () => {
      if (readingPartial || refreshSettled || activeRequest.current !== controller || controller.signal.aborted) return;
      readingPartial = true;
      try {
        const partial = await fetchResearch(controller.signal);
        if (!refreshSettled && activeRequest.current === controller && !controller.signal.aborted) setResults(partial);
      } catch {
        // The original refresh request reports failures. A partial refresh is opportunistic.
      } finally {
        readingPartial = false;
      }
    }, 1500) : undefined;
    try {
      const next = await (refresh ? refreshResearch : fetchResearch)(controller.signal);
      refreshSettled = true;
      if (!controller.signal.aborted) {
        setResults(next);
        if (refresh) await onRefreshed();
      }
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(failure instanceof Error ? failure.message : "未能读取投研记录。");
      }
    } finally {
      if (partialTimer !== undefined) window.clearInterval(partialTimer);
      if (activeRequest.current === controller) {
        activeRequest.current = null;
        setOperation(null);
      }
    }
  }, [onRefreshed]);

  useEffect(() => {
    if (!backendOnline) {
      activeRequest.current?.abort();
      activeRequest.current = null;
      setOperation(null);
      return;
    }
    void load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, 30_000);
    return () => {
      window.clearInterval(timer);
      activeRequest.current?.abort();
      activeRequest.current = null;
    };
  }, [backendOnline, load]);

  useEffect(() => {
    if (backendOnline && refreshTrigger) void load();
  }, [backendOnline, load, refreshTrigger]);

  const items = results?.items ?? [];
  const displayed = filterResearch(project ? items.filter(item => item.projectId === project.id) : items,
    { ...filters, showAllDisciplines: showAllDisciplines || Boolean(project) });
  function setFilter<K extends keyof ResearchFilters>(key: K, value: ResearchFilters[K]) {
    setFilters(previous => ({ ...previous, [key]: value }));
  }

  async function saveExport(format: "markdown" | "zip") {
    setExporting(true);
    setExportError("");
    try {
      await exportResearchFile(format);
    } catch (failure) {
      setExportError(failure instanceof Error ? failure.message : "无法导出投研记录。");
    } finally {
      setExporting(false);
    }
  }

  return (
    <section aria-labelledby="research-heading" className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">
      <div className="executive-page space-y-4">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="research-heading" className="text-2xl font-bold tracking-tight text-[var(--pv-text)]">投研研究</h2>
          <div className="flex flex-wrap items-center gap-2">
            {onOpenSourceSettings && <button type="button" className={controlClass}
              onClick={onOpenSourceSettings}>信源状态</button>}
            {backendOnline && Boolean(results?.total) && (
              <details className="relative">
                <summary className={controlClass + " inline-flex cursor-pointer list-none items-center gap-2 font-semibold hover:bg-[var(--pv-surface-subtle)] [&::-webkit-details-marker]:hidden"}>
                  <IconDownload /> {exporting ? "正在导出…" : "导出投研库"} <IconChevronDown />
                </summary>
                <div className="absolute right-0 top-full z-10 mt-1.5 grid w-max gap-1 rounded-lg border border-[var(--pv-border)] bg-[var(--pv-surface)] p-2">
                  <button type="button" disabled={exporting} className={textButton + " justify-start p-1"} onClick={() => void saveExport("markdown")}>导出 Markdown</button>
                  <button type="button" disabled={exporting} className={textButton + " justify-start p-1"} onClick={() => void saveExport("zip")}>导出 ZIP 与证据索引</button>
                </div>
              </details>
            )}
            <button
              type="button"
              onClick={() => void load(true)}
              disabled={!backendOnline || operation !== null}
              className="min-h-9 rounded-lg bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] px-3 inline-flex items-center gap-2 text-sm font-semibold enabled:hover:bg-[var(--pv-primary-hover)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--pv-primary)] disabled:opacity-55"
            >
              <IconRefresh className="h-4 w-4" />
              {operation === "refresh" ? "正在采集…" : "增量刷新"}
            </button>
          </div>
        </header>
        {project && (
          <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-[var(--pv-border)] pb-3">
            <p className="break-words text-sm text-[var(--pv-text-secondary)]">当前项目 <strong>{project.name}</strong></p>
            <button type="button" onClick={onClearProject} className={textButton}>返回全部投研记录</button>
          </div>
        )}
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="记录状态">
          {(["all", "confirmed", "provisional", "lead"] as const).map(status => (
            <button
              key={status}
              type="button"
              aria-pressed={status === filters.status}
              onClick={() => setFilter("status", status)}
              className={
                "min-h-9 rounded-lg border px-3 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)] " +
                (status === filters.status
                  ? "border-[var(--pv-primary)] bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)]"
                  : "border-[var(--pv-border)] bg-[var(--pv-surface)] text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface-subtle)]")
              }
            >
              {status === "all" ? "全部记录" : researchStatusLabels[status]}
            </button>
          ))}
        </div>
        <div className="grid grid-cols-2 gap-x-3 gap-y-2 sm:flex sm:flex-wrap" role="group" aria-label="投研筛选">
          {onShowAllDisciplines && !project &&
            <DisciplineToggle enabled={Boolean(showAllDisciplines)} onChange={onShowAllDisciplines} />}
          <label className="min-w-0 flex flex-col gap-1 text-xs text-[var(--pv-text-muted)]">
            来源地区
            <select className={controlClass} value={filters.region} onChange={event => setFilter("region", event.target.value as ResearchFilters["region"])}>
              <option value="all">全部地区</option><option value="cn">国内</option><option value="global">国外</option>
            </select>
          </label>
          <label className="min-w-0 flex flex-col gap-1 text-xs text-[var(--pv-text-muted)]">
            捕获时间
            <select className={controlClass} value={filters.capturedWithinDays} onChange={event => setFilter("capturedWithinDays", Number(event.target.value))}>
              <option value="0">不限时间</option><option value="1">过去 24 小时</option><option value="7">过去 7 天</option><option value="30">过去 30 天</option>
            </select>
          </label>
          <label className="min-w-0 flex flex-col gap-1 text-xs text-[var(--pv-text-muted)]">
            项目活跃度
            <select className={controlClass} value={filters.vitality} onChange={event => setFilter("vitality", event.target.value as ResearchFilters["vitality"])}>
              <option value="all">全部状态</option>
              {Object.entries(vitalityLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <label className="min-w-0 flex flex-col gap-1 text-xs text-[var(--pv-text-muted)]">
            商用许可尽调
            <select className={controlClass} value={filters.licenseReview} onChange={event => setFilter("licenseReview", event.target.value as ResearchFilters["licenseReview"])}>
              <option value="all">全部许可分类</option>
              {Object.entries(licenseLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          <label className="min-w-0 flex flex-col gap-1 text-xs text-[var(--pv-text-muted)]">
            证据完备度
            <select className={controlClass} value={filters.minEvidence} onChange={event => setFilter("minEvidence", Number(event.target.value))}>
              <option value="0">不限证据类数</option><option value="1">至少 1 类</option><option value="2">至少 2 类</option><option value="3">至少 3 类</option><option value="4">至少 4 类</option>
            </select>
          </label>
        </div>
        {!backendOnline && <p role="status" className="py-4 text-sm text-[var(--pv-text-secondary)]">连接本地引擎后可读取投研记录。</p>}
        {exportError && <p role="alert" className="text-sm text-[var(--pv-stale-fg)]">{exportError}</p>}
        {error && (
          <div className="flex flex-wrap items-center gap-3 rounded-lg bg-[var(--pv-stale-bg)] p-3 text-sm text-[var(--pv-stale-fg)]" role="alert">
            {error}
            <button type="button" onClick={() => void load()} disabled={operation !== null} className={textButton}>重试读取</button>
          </div>
        )}
        <div aria-busy={operation !== null} className="space-y-3">
          {backendOnline && !results && !error && (
            <p role="status" className="rounded-xl border border-[var(--pv-border)] bg-[var(--pv-bg-elevated)] p-5 text-sm text-[var(--pv-text-secondary)]">正在读取本地投研记录…</p>
          )}
          {results && (
            <p className="text-sm tabular-nums text-[var(--pv-text-secondary)]" aria-live="polite">
              {displayed.length} 条匹配线索
            </p>
          )}
          {results && !displayed.length && (
            <p className="rounded-xl border border-[var(--pv-border)] bg-[var(--pv-bg-elevated)] p-5 text-sm text-[var(--pv-text-secondary)]">
              {project ? "当前项目在所选条件下暂无匹配的投研证据。" :
                results.total ? "当前筛选条件下没有匹配记录。" : "暂无投研记录，点击「增量刷新」从官方公告和可用订阅源采集。"}
            </p>
          )}
          {displayed.map(item => <ResearchRecord key={item.id} item={item} onOpenProject={onOpenProject}
            onOpenRepository={onOpenRepository} />)}
        </div>
      </div>
    </section>
  );
}
