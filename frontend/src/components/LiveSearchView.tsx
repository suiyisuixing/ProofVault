import React, { useEffect, useState } from "react";
import { DAILY_SECTIONS } from "../dailyReading";
import { createManualProject, fetchProjects, recordToArticleCard, searchLive } from "../services/apiClient";
import type { ContentSection, IntelligenceRecord, LiveSearchItem, RegionScope } from "../types/intelligence";
import { IconExternal, IconSearch } from "./Icons";
import { EarlyResearchToggle } from "./EarlyResearchToggle";
import { categoryLabels } from "../workspaceReading";
import { AuditEvidenceDrawer, type AuditDrawerRequest } from "./AuditEvidenceDrawer";
import { businessLink, businessText, EvidenceBadge } from "./ExecutiveEvidence";
import { BusinessDate } from "./ProjectEvidenceDates";

interface Props {
  initialQuery: string;
  initialLocal?: boolean;
  localOnly?: boolean;
  backendOnline: boolean;
  onOpenProject: (id: string) => void;
  onImported: () => Promise<void>;
  earlyResearch: boolean;
  onEarlyResearchChange: (enabled: boolean) => void;
  onDiligence: (target: { id?: string; query?: string }) => void;
}

interface SearchResults {
  items: LiveSearchItem[];
  durationMs?: number;
  expandedQueries?: string[];
}

type ImportState = { projectId: string } | { error: string } | { pending: true };

const field = "px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)]";
const secondaryButton = "px-3 py-2 rounded-lg border border-[var(--pv-border)] bg-[var(--pv-surface)] text-xs font-semibold text-[var(--pv-link)] hover:bg-[var(--pv-surface-subtle)] disabled:opacity-50";
const primaryButton = "px-3.5 py-2 rounded-lg bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] hover:bg-[var(--pv-primary-hover)] text-xs font-semibold disabled:opacity-50";

function localResult(record: IntelligenceRecord): LiveSearchItem {
  const card = recordToArticleCard(record, record.outputLanguage ?? "original");
  return {
    id: record.id,
    origin: "local_vault",
    inVaultProjectId: record.id,
    section: card.section,
    region: record.region,
    sourceName: "本地库",
    title: card.title,
    url: card.primaryUrl,
    extraUrls: card.links.map(link => link.url).filter(url => url !== card.primaryUrl),
    snippet: card.paragraphs.join(" "),
    highlights: card.highlights,
    publishedAt: record.paper?.publishedAt ?? "",
    researchCategory: record.researchCategory
  };
}

function webUrl(url: string): URL | null {
  try {
    const parsed = new URL(url);
    return ["https:", "http:"].includes(parsed.protocol) && !parsed.username && !parsed.password ? parsed : null;
  } catch {
    return null;
  }
}

export const LiveSearchView: React.FC<Props> = ({
  initialQuery, initialLocal = false, localOnly = false, backendOnline, onOpenProject, onImported, earlyResearch, onEarlyResearchChange, onDiligence
}) => {
  const [draft, setDraft] = useState(initialQuery);
  const [request, setRequest] = useState<{ query: string } | null>(initialQuery ? { query: initialQuery } : null);
  const [preferredMode, setMode] = useState<"combined" | "local">(initialLocal || localOnly ? "local" : "combined");
  const mode = localOnly ? "local" : preferredMode;
  const [region, setRegion] = useState<RegionScope>("all");
  const [section, setSection] = useState<ContentSection>("all");
  const [result, setResult] = useState<SearchResults | null>(null);
  const [error, setError] = useState("");
  const [searching, setSearching] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [imports, setImports] = useState<Record<string, ImportState>>({});
  const [importing, setImporting] = useState(false);
  const [audit, setAudit] = useState<AuditDrawerRequest | null>(null);

  useEffect(() => {
    if (!backendOnline || (!request && mode === "combined")) return;
    const controller = new AbortController();
    const query = request?.query ?? "";
    setSearching(true);
    setError("");
    setResult(null);
    setSelected([]);

    const load = mode === "combined"
      ? searchLive({ query, region, section, ...(earlyResearch ? { earlyResearch: true } : {}) }, controller.signal)
      : fetchProjects({ q: query, region, section, sort: "updated", topic: "", onlyActive: false, signal: controller.signal, earlyResearch })
        .then(data => ({ items: data.items.map(localResult) }));
    load.then(data => {
      if (!controller.signal.aborted) setResult(data);
    }).catch(err => {
      if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "搜索失败，请重试。");
    }).finally(() => {
      if (!controller.signal.aborted) setSearching(false);
    });
    return () => controller.abort();
  }, [backendOnline, request, mode, region, section, earlyResearch]);

  const items = backendOnline ? (result?.items ?? []) : [];
  const addToVault = async (candidates: LiveSearchItem[]) => {
    if (importing) return;
    const remaining = candidates.filter(item => item.origin === "live_web" && !item.inVaultProjectId &&
      !("projectId" in (imports[item.url] ?? {})));
    if (!remaining.length) return;
    setImporting(true);
    setImports(prev => ({ ...prev, ...Object.fromEntries(remaining.map(item => [item.url, { pending: true }])) }));

    const saveOne = async (item: LiveSearchItem) => {
      try {
        const project = await createManualProject({
          url: item.url,
          region: item.region,
          section: item.section ?? undefined
        });
        setImports(prev => ({ ...prev, [item.url]: { projectId: project.id } }));
        setSelected(prev => prev.filter(id => id !== item.id));
        return true;
      } catch (err) {
        setImports(prev => ({ ...prev, [item.url]: { error: err instanceof Error ? err.message : "核验入库失败。" } }));
        return false;
      }
    };

    try {
      let savedAny = false;
      for (let i = 0; i < remaining.length; i += 2) {
        const outcomes = await Promise.all(remaining.slice(i, i + 2).map(saveOne));
        savedAny ||= outcomes.some(Boolean);
      }
      if (savedAny) await onImported();
    } finally {
      setImporting(false);
    }
  };

  const localCount = items.filter(item => item.origin === "local_vault").length;
  const canSubmit = backendOnline && (mode === "local" || draft.trim().length > 0);
  const selectedItems = items.filter(item => selected.includes(item.id));

  return (
    <main className="flex-1 min-w-0 min-h-0 overflow-y-auto px-4 py-5 sm:px-8 sm:py-7">
      <div className="mx-auto max-w-5xl space-y-4">
        <header>
          <h2 className="text-xl sm:text-2xl font-bold tracking-tight">全网与库内搜索</h2>
        </header>

        <form
          aria-label="搜索论文、项目、赛事"
          role="search"
          className="space-y-3 pb-4 border-b border-[var(--pv-border)]"
          onSubmit={event => {
            event.preventDefault();
            if (canSubmit) setRequest({ query: draft.trim() });
          }}
        >
          <div className="flex items-stretch gap-2">
            <input
              type="search"
              value={draft}
              onChange={event => setDraft(event.target.value)}
              maxLength={240}
              placeholder="搜索论文、项目、赛事"
              aria-label="关键词"
              className={`min-w-0 flex-1 text-sm ${field}`}
            />
            <button type="submit" disabled={!canSubmit} className={`shrink-0 inline-flex items-center gap-1.5 ${primaryButton}`}>
              <IconSearch className="w-3.5 h-3.5" />
              {mode === "combined" ? "全网快搜" : "搜索本地库"}
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <label className="inline-flex items-center gap-1.5 text-[var(--pv-text-secondary)]">
              搜索方式
              <select
                value={mode} disabled={localOnly}
                onChange={event => {
                  const next = event.target.value as typeof mode;
                  setMode(next);
                  if (next === "combined" && !request?.query) {
                    setRequest(draft.trim() ? { query: draft.trim() } : null);
                    setResult(null);
                    setError("");
                    setSearching(false);
                  }
                }}
                className={field}
              >
                <option value="combined">全网实时 + 本地库</option>
                <option value="local">仅筛本地库</option>
              </select>
            </label>
            <EarlyResearchToggle enabled={earlyResearch} onChange={onEarlyResearchChange} />
            <label className="inline-flex items-center gap-1.5 text-[var(--pv-text-secondary)]">
              范围
              <select value={region} onChange={event => setRegion(event.target.value as RegionScope)} className={field}>
                <option value="all">全部</option>
                <option value="cn">国内</option>
                <option value="global">国外</option>
              </select>
            </label>
            <label className="inline-flex items-center gap-1.5 text-[var(--pv-text-secondary)]">
              分类
              <select value={section} onChange={event => setSection(event.target.value as ContentSection)} className={field}>
                <option value="all">全部</option>
                <option value="papers">论文</option>
                <option value="awards">获奖</option>
                <option value="github">开源</option>
              </select>
            </label>
          </div>
        </form>

        {error && backendOnline && <p role="alert" className="text-sm text-[var(--pv-danger-fg)]">{error}</p>}
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--pv-text-muted)]" aria-live="polite">
          <span>
            {!backendOnline ? "连接本地引擎后可搜索。" : searching ? "正在检索…" : result ? (
              <>
                本地库 {localCount} 条{mode === "combined" && ` · 全网 ${items.length - localCount} 条`}
                {result.durationMs !== undefined && ` · ${(result.durationMs / 1000).toFixed(2)} 秒`}
                {result.expandedQueries && result.expandedQueries.length > 1 && ` · 检索词：${result.expandedQueries.join(" / ")}`}
              </>
            ) : null}
          </span>
          {selectedItems.length > 0 && (
            <button type="button" disabled={importing} onClick={() => void addToVault(selectedItems)} className={secondaryButton}>
              核验并入库（{selectedItems.length}）
            </button>
          )}
        </div>

        {backendOnline && !searching && result && items.length === 0 && (
          <p className="py-8 text-center text-sm text-[var(--pv-text-secondary)]">
            {earlyResearch ? "没有匹配的早期线索。关闭早期投研模式可查看全部结果。" : "没有匹配结果，可调整关键词或筛选范围。"}
          </p>
        )}

        <ul className="rounded-xl border border-[var(--pv-border)] bg-[var(--pv-surface)] divide-y divide-[var(--pv-border)] overflow-hidden empty:hidden" aria-label="搜索结果">
          {items.map(item => {
            const importState = imports[item.url];
            const checked = selected.includes(item.id);
            const projectId = item.inVaultProjectId || (importState && "projectId" in importState ? importState.projectId : "");
            const primaryUrl = webUrl(item.url);
            const primaryLink = businessLink(item.url);
            const extraUrls = Array.from(new Set(item.extraUrls)).map(webUrl).filter((url): url is URL =>
              Boolean(url && url.href !== primaryUrl?.href)
            );
            const purpose = DAILY_SECTIONS.find(group => group.id === item.section)?.label;
            return (
              <li key={`${item.origin}:${item.id}`} className="px-4 py-3.5 flex flex-wrap items-start gap-x-3 gap-y-2">
                {primaryUrl && !projectId && item.origin === "live_web" && (
                  <input
                    type="checkbox"
                    aria-label={`选择 ${item.title}`}
                    checked={checked}
                    disabled={importing}
                    onChange={event => setSelected(prev => event.target.checked ? [...prev, item.id] : prev.filter(id => id !== item.id))}
                    className="mt-1.5 shrink-0"
                  />
                )}
                <div className="flex-1 basis-56 min-w-0 space-y-1.5">
                  <h3 className="text-sm font-bold break-words">
                    {primaryLink ? (
                      <a href={primaryLink} target="_blank" rel="noopener noreferrer" className="text-[var(--pv-link)] hover:underline underline-offset-4">
                        {businessText(item.title)} <IconExternal className="w-3.5 h-3.5 inline-block align-text-bottom" />
                      </a>
                    ) : businessText(item.title)}
                  </h3>
                  <p className="flex flex-wrap gap-x-2 gap-y-0.5 text-xs text-[var(--pv-text-muted)]">
                    <span>{businessText(item.sourceName)} · {item.region === "cn" ? "国内" : "国外"}{purpose && ` · ${purpose}`}</span>
                    {item.researchCategory && item.researchCategory !== "unreviewed" && <span>{categoryLabels[item.researchCategory]}</span>}
                    {item.publishedAt && <BusinessDate value={item.publishedAt} />}
                    {item.highlights.map((highlight, index) => <span key={index} className="tabular">{businessText(highlight)}</span>)}
                  </p>
                  {item.snippet && <p className="text-sm leading-relaxed break-words text-[var(--pv-text-secondary)]">{businessText(item.snippet)}</p>}
                  {item.origin === "live_web" && (primaryUrl || extraUrls.length > 0) && (
                    <EvidenceBadge count={0} onClick={() => setAudit({
                      title: item.title,
                      evidence: [primaryUrl, ...extraUrls].flatMap((url, index) => url ? [{
                        url: url.href, label: index ? "补充来源 " + index : "检索主来源"
                      }] : [])
                    })} />
                  )}
                  {importState && "error" in importState && (
                    <p role="alert" className="text-xs text-[var(--pv-danger-fg)]">核验未完成：{importState.error}</p>
                  )}
                </div>
                {(projectId || item.section === "awards" || !!primaryUrl && ["github.com", "gitee.com", "arxiv.org"].includes(primaryUrl.hostname.replace(/^www\./, ""))) && (
                  <button type="button" className={secondaryButton}
                    onClick={() => onDiligence({
                      id: projectId || undefined,
                      query: item.section === "awards" ? item.title : primaryUrl?.href ?? item.title
                    })}>项目尽调</button>
                )}
                {projectId ? (
                  <button
                    type="button"
                    onClick={() => onOpenProject(projectId)}
                    className={secondaryButton}
                  >
                    已在库中 · 查看对账
                  </button>
                ) : primaryUrl && item.origin === "live_web" ? (
                  <button
                    type="button"
                    onClick={() => void addToVault([item])}
                    disabled={importing}
                    className={secondaryButton}
                  >
                    {importState && "pending" in importState ? "正在核验…" : "核验入库并加入今日内容"}
                  </button>
                ) : null}
              </li>
            );
          })}
        </ul>
      </div>
      <AuditEvidenceDrawer request={audit} onClose={() => setAudit(null)} />
    </main>
  );
};
