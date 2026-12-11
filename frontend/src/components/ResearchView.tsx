import { useCallback, useEffect, useRef, useState } from "react";
import type { ResearchEvidence, ResearchItem, ResearchResponse, ResearchSourceState } from "../types/research";
import { exportResearchFile, fetchResearch, refreshResearch, saveResearchSnapshot } from "../services/apiClient";
import {
  anchorLabel, filterResearch, licenseLabels, publicResearchLink, researchDefaultFilters,
  type ResearchFilters, researchStatusLabels, vitalityLabels, vitalityLabel
} from "../researchReading";
import { IconChevronDown, IconDownload, IconExternal, IconRefresh, IconShield } from "./Icons";
import { DisciplineToggle, ProjectEvidenceDates } from "./ProjectEvidenceDates";

const timeFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
const numericFormat = new Intl.NumberFormat("zh-CN");
const deltaFormat = new Intl.NumberFormat("zh-CN", { signDisplay: "exceptZero" });
const sourceLabels: Record<keyof ResearchResponse["sources"], string> = {
  official: "赛事官方来源",
  crawl4ai: "Crawl4AI",
  publicFeeds: "公开 RSS / Atom",
  wechatPublic: "公开微信公众号",
  wechatExporter: "本地公众号兼容服务"
};
const sourceStatusLabels: Record<string, string> = {
  online: "在线", ok: "在线", active: "在线", ready: "就绪", available: "就绪",
  offline: "离线", unauthenticated: "待扫码", waiting_login: "待扫码", needs_login: "待扫码",
  needs_auth: "待扫码", login_required: "待扫码", not_configured: "未配置",
  not_installed: "未安装", disabled: "未启用", idle: "待运行", degraded: "部分可用",
  pending: "待首次采集", empty: "本轮无结果", checking: "检查中", error: "检查失败", timeout: "超时"
};
const evidenceLabels: Record<ResearchEvidence["kind"], string> = {
  notice: "公告", attachment: "名单附件", feed: "订阅条目", rendered: "渲染页面",
  repository: "代码仓", demo: "演示"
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
    </div>
  );
}

const controlClass = "min-h-9 rounded-lg border border-[var(--pv-border)] bg-[var(--pv-surface)] px-2.5 py-1.5 text-sm text-[var(--pv-text)] focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)]";
const textButton = "inline-flex items-center justify-center gap-1.5 rounded-md text-sm font-semibold text-[var(--pv-link)] hover:underline underline-offset-4 focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)] disabled:cursor-wait disabled:opacity-60";

function EvidenceList({ item }: { item: ResearchItem }) {
  const [saving, setSaving] = useState("");
  const [saveError, setSaveError] = useState("");

  async function save(evidence: ResearchEvidence) {
    setSaving(evidence.sha256);
    setSaveError("");
    try {
      await saveResearchSnapshot(evidence);
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : "无法读取原始快照。");
    } finally {
      setSaving("");
    }
  }

  return (
    <div className="space-y-4 py-3 text-sm">
      <h4 className="font-semibold text-[var(--pv-text)]">原文证据</h4>
      {item.evidence.length ? (
        <ul className="divide-y divide-[var(--pv-border)]">
          {item.evidence.map((evidence, index) => {
            const url = publicResearchLink(evidence.url);
            const supportsDownload = /^[a-f0-9]{64}$/i.test(evidence.sha256);
            return (
              <li key={index} className="space-y-2 py-3 first:pt-0">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <p className="min-w-0 break-words font-semibold text-[var(--pv-text)]">
                    {evidence.label || evidenceLabels[evidence.kind]}
                    {evidence.anchor && (
                      <span className="ml-2 font-normal text-[var(--pv-text-secondary)]">{anchorLabel(evidence.anchor)}</span>
                    )}
                  </p>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    {url && (
                      <a href={url} target="_blank" rel="noopener noreferrer" className={textButton}>
                        原始来源 <IconExternal />
                      </a>
                    )}
                    {supportsDownload && (
                      <button type="button" disabled={Boolean(saving)} onClick={() => void save(evidence)} className={textButton}>
                        <IconDownload /> {saving === evidence.sha256 ? "读取中…" : "保存原始快照"}
                      </button>
                    )}
                  </div>
                </div>
                {evidence.quote && <blockquote className="break-words text-[var(--pv-text-secondary)] leading-relaxed">{evidence.quote}</blockquote>}
                {evidence.fetchedAt && (
                  <p className="text-xs tabular-nums text-[var(--pv-text-muted)]">
                    抓取 <ResearchTime value={evidence.fetchedAt} />
                    {evidence.httpStatus > 0 && " · HTTP " + evidence.httpStatus}
                  </p>
                )}
                {supportsDownload && <p className="break-all text-xs text-[var(--pv-text-muted)]">SHA-256 <code>{evidence.sha256}</code></p>}
              </li>
            );
          })}
        </ul>
      ) : <p className="text-[var(--pv-text-secondary)]">本条目暂无可用的本地原文快照。</p>}
      {saveError && <p role="alert" className="text-[var(--pv-stale-fg)]">{saveError}</p>}
      {item.associations.length > 0 && (
        <div className="space-y-2 border-t border-[var(--pv-border)] pt-3">
          <h4 className="font-semibold text-[var(--pv-text)]">项目关联</h4>
          <ul className="space-y-2">
            {item.associations.map((association, index) => {
              const url = publicResearchLink(association.url);
              const title = association.title || (association.kind === "repository" ? "代码仓" : "路演演示");
              return (
                <li key={index} className="space-y-1 text-[var(--pv-text-secondary)]">
                  <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                    <span className={association.status === "verified" ? "font-semibold text-[var(--pv-verified-fg)]" : "font-semibold"}>
                      {association.status === "verified" ? "交叉核验通过" : "候选待核实关联"}
                    </span>
                    {url ? <a className={textButton} href={url} target="_blank" rel="noopener noreferrer">{title}<IconExternal /></a> : title}
                  </p>
                  {association.reason && <p className="break-words">{association.reason}</p>}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}

export function ResearchRecord({ item, onOpenProject, openEvidence }: {
  item: ResearchItem;
  onOpenProject: (id: string) => void;
  openEvidence?: boolean;
}) {
  const signals = item.signals;
  const metadata = [item.publisher, item.event, item.edition, item.track, item.institution].filter(Boolean).join(" · ");
  const tier = item.status !== "lead" && item.tier;
  return (
    <article className="bg-[var(--pv-surface)] border border-[var(--pv-border)] rounded-xl p-4 sm:p-5 space-y-4">
      <div className="flex flex-col justify-between gap-2 sm:flex-row">
        <div className="min-w-0">
          <h3 className="break-words text-lg font-bold tracking-tight text-[var(--pv-text)]">{item.title}</h3>
          {metadata && <p className="mt-1 break-words text-sm text-[var(--pv-text-secondary)]">{metadata}</p>}
        </div>
        <div className="flex flex-wrap items-start gap-2 text-xs leading-6">
          <span className={
            "px-2 font-semibold rounded " + (item.status === "confirmed"
              ? "bg-[var(--pv-award-bg)] text-[var(--pv-award-fg)]"
              : "bg-[var(--pv-surface-subtle)] text-[var(--pv-text-secondary)]")
          }>
            {researchStatusLabels[item.status]}{tier && " · " + tier}
          </span>
          <span className="text-[var(--pv-text-secondary)]">{item.region === "cn" ? "国内" : "国外"}</span>
        </div>
      </div>
      <ProjectEvidenceDates awardDate={item.awardDate} eventDate={item.publishedAt}
        firstCapturedAt={item.capturedAt} latestActivityAt={signals.latestActivityAt} />
      {item.description && <p className="max-w-[74ch] break-words text-sm leading-relaxed text-[var(--pv-text-secondary)]">{item.description}</p>}
      <dl className="grid grid-cols-1 gap-x-5 gap-y-3 border-y border-[var(--pv-border)] py-3 text-sm min-[460px]:grid-cols-2 lg:grid-cols-4">
        <div className="space-y-0.5">
          <dt className="text-xs text-[var(--pv-text-muted)]">星标观测</dt>
          <dd className="font-semibold tabular-nums text-[var(--pv-text)]">
            {signals.stars === null ? "待核验" : numericFormat.format(signals.stars)}
          </dd>
          {signals.observation === "baseline" && (
            <dd className="text-xs text-[var(--pv-text-secondary)]">首次观测基线（待后续复测增量）</dd>
          )}
          {signals.observation === "history" && (
            <dd className="text-xs tabular-nums text-[var(--pv-text-secondary)]">
              24 小时 {signals.delta24h === null ? "待观测" : deltaFormat.format(signals.delta24h)}
              {" · "}7 天 {signals.delta7d === null ? "待观测" : deltaFormat.format(signals.delta7d)}
            </dd>
          )}
          {signals.observedAt && <dd className="text-xs text-[var(--pv-text-muted)]"><ResearchTime value={signals.observedAt} /></dd>}
        </div>
        <div className="space-y-0.5">
          <dt className="text-xs text-[var(--pv-text-muted)]">项目活跃度</dt>
          <dd className="font-semibold text-[var(--pv-text)]">{vitalityLabel(signals.vitality)}</dd>
          {signals.latestCommitAt && (
            <dd className="text-xs text-[var(--pv-text-secondary)]">最近提交 <ResearchTime value={signals.latestCommitAt} /></dd>
          )}
          {signals.commitCount30d !== null && (
            <dd className="text-xs tabular-nums text-[var(--pv-text-secondary)]">近 30 天观测到 {numericFormat.format(signals.commitCount30d)} 次提交</dd>
          )}
        </div>
        <div className="space-y-0.5">
          <dt className="text-xs text-[var(--pv-text-muted)]">商用许可尽调</dt>
          <dd className="break-words font-semibold text-[var(--pv-text)]">{licenseLabels[signals.licenseReview]}</dd>
          {signals.license && <dd className="break-all text-xs text-[var(--pv-text-secondary)]">{signals.license}</dd>}
        </div>
        <div className="space-y-0.5">
          <dt className="text-xs text-[var(--pv-text-muted)]">赛道</dt>
          <dd className="text-xs text-[var(--pv-text-secondary)]">
            {item.softwareTrack === "software" ? "软件 / 数字技术" : item.softwareTrack === "other" ? "其他学科" : "待核验"}
          </dd>
        </div>
      </dl>
      <details className="group" open={openEvidence}>
        <summary className="inline-flex cursor-pointer list-none items-center gap-2 rounded-md text-sm font-semibold text-[var(--pv-link)] hover:underline focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)] [&::-webkit-details-marker]:hidden">
          <IconShield />
          回查证据
          <span className="font-normal tabular-nums text-[var(--pv-text-secondary)]">
            {signals.evidenceCount > 0 ? signals.evidenceCount + "／4 类证据" : "待补证"}
            {item.associations.some(association => association.status === "candidate") && " · 有待核实关联"}
          </span>
          <IconChevronDown className="h-3.5 w-3.5 group-open:rotate-180" />
        </summary>
        <EvidenceList item={item} />
        {item.projectId && (
          <button type="button" onClick={() => onOpenProject(item.projectId)} className={textButton}>
            打开项目对账
          </button>
        )}
      </details>
    </article>
  );
}

interface Props {
  backendOnline: boolean;
  refreshTrigger: number;
  project: { id: string; name: string } | null;
  onClearProject: () => void;
  onOpenProject: (id: string) => void;
  onRefreshed: () => Promise<boolean>;
  showAllDisciplines?: boolean;
  onShowAllDisciplines?: (enabled: boolean) => void;
}

export function ResearchView({ backendOnline, refreshTrigger, project, onClearProject, onOpenProject, onRefreshed,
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
    try {
      const next = await (refresh ? refreshResearch : fetchResearch)(controller.signal);
      if (!controller.signal.aborted) {
        setResults(next);
        if (refresh) await onRefreshed();
      }
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(failure instanceof Error ? failure.message : "未能读取投研记录。");
      }
    } finally {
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
      <div className="mx-auto max-w-[1240px] space-y-4">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="research-heading" className="text-2xl font-bold tracking-tight text-[var(--pv-text)]">投研研究</h2>
          <div className="flex flex-wrap items-center gap-2">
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
        {results && (
          <section aria-label="投研数据源状态" className="grid gap-3 border-y border-[var(--pv-border)] py-3 text-xs text-[var(--pv-text-secondary)] grid-cols-2 md:grid-cols-3 xl:grid-cols-5">
            {(Object.keys(sourceLabels) as (keyof ResearchResponse["sources"])[]).map(key => (
              <SourceState key={key} name={sourceLabels[key]} state={results.sources[key] ?? { status: "pending", updatedAt: "", detail: "" }} />
            ))}
          </section>
        )}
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
              {displayed.length} 条记录{results.total > results.items.length && " · 当前载入 " + results.items.length + "／" + results.total + " 条"}
            </p>
          )}
          {results && !displayed.length && (
            <p className="rounded-xl border border-[var(--pv-border)] bg-[var(--pv-bg-elevated)] p-5 text-sm text-[var(--pv-text-secondary)]">
              {project ? "当前项目在所选条件下暂无匹配的投研证据。" :
                results.total ? "当前筛选条件下没有匹配记录。" : "暂无投研记录，点击「增量刷新」从官方公告和可用订阅源采集。"}
            </p>
          )}
          {displayed.map(item => <ResearchRecord key={item.id} item={item} onOpenProject={onOpenProject} openEvidence={project ? true : undefined} />)}
        </div>
      </div>
    </section>
  );
}
