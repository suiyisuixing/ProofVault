import React, { useEffect, useRef, useState } from "react";
import {
  IntelligenceRecord,
  LinkVerifyReport,
  ProjectAuditResponse
} from "../types/intelligence";
import { saveViewPreference, fetchProjectAudit, verifyProjectLinks } from "../services/apiClient";
import { BusinessDate, ProjectEvidenceDates, ProjectVitality } from "./ProjectEvidenceDates";
import { AuditEvidenceDrawer, type AuditDrawerRequest, type AuditClaim } from "./AuditEvidenceDrawer";
import { archiveAudit, businessLink, businessText, EvidenceBadge, evidenceCount, repositoryRoleLabels, legacyMetricCount, metricLabel } from "./ExecutiveEvidence";
import {
  IconAuditLog,
  IconAward,
  IconCheck,
  IconChevronDown,
  IconExternal,
  IconGithub,
  IconGrip,
  IconShield,
  IconStar,
  IconSwap
} from "./Icons";

interface Props {
  records: IntelligenceRecord[];
  selectedId: string;
  onSelect: (id: string) => void;
  compareIds: string[];
  onToggleCompare: (id: string) => void;
  onSaveNotes: (id: string, notes: string) => Promise<void>;
  backendOnline: boolean;
  onOpenGlobalAudit: () => void;
  onOpenResearch?: (record: IntelligenceRecord) => void;
  onOpenDiligence?: (record: IntelligenceRecord) => void;
}

type ModuleId = "telemetry" | "ledger" | "audit" | "sources" | "notes";

interface ModuleLayoutConfig {
  order: ModuleId[];
  collapsed: Record<ModuleId, boolean>;
  halfWidth: Record<ModuleId, boolean>;
}

const DEFAULT_MODULE_LAYOUT: ModuleLayoutConfig = {
  order: ["telemetry", "ledger", "audit", "sources", "notes"],
  collapsed: {
    telemetry: false,
    ledger: false,
    audit: true, // Collapsible by default as requested, 1-click to expand full public evidence!
    sources: false,
    notes: false
  },
  halfWidth: {
    telemetry: false,
    ledger: false,
    audit: false,
    sources: true,
    notes: true
  }
};

const MODULE_TITLES: Record<ModuleId, string> = {
  telemetry: "项目概况",
  ledger: "关键声明",
  audit: "溯源记录",
  sources: "公开来源",
  notes: "个人研读批注"
};

export const AuditLedgerView: React.FC<Props> = ({
  records,
  selectedId,
  onSelect,
  compareIds,
  onToggleCompare,
  onSaveNotes,
  backendOnline,
  onOpenGlobalAudit,
  onOpenResearch,
  onOpenDiligence
}) => {
  const current = records.find(r => r.id === selectedId) || records[0] || null;

  // Resizable & Swappable Split Pane state
  const [sidebarWidth, setSidebarWidth] = useState<number>(() => {
    const saved = Number(localStorage.getItem("pv_sidebar_width"));
    return saved >= 240 && saved <= 640 ? saved : 370;
  });
  const [sidebarOnRight, setSidebarOnRight] = useState<boolean>(() => {
    return localStorage.getItem("pv_sidebar_right") === "1";
  });
  const draggingSplitRef = useRef(false);

  // Draggable, Reorderable & Collapsible Module Cards state
  const [modLayout, setModLayout] = useState<ModuleLayoutConfig>(() => {
    try {
      const raw = localStorage.getItem("pv_module_layout_v1");
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed.order) && parsed.order.length === 5) return parsed;
      }
    } catch {
      // use default
    }
    return DEFAULT_MODULE_LAYOUT;
  });
  const [draggedMod, setDraggedMod] = useState<ModuleId | null>(null);
  const [dragOverMod, setDragOverMod] = useState<ModuleId | null>(null);

  // Notes, Link Verify & Project Audit states
  const [noteError, setNoteError] = useState("");
  const [noteDraft, setNoteDraft] = useState<string>("");
  const [editingNoteId, setEditingNoteId] = useState<string | null>(null);
  const [verifyingId, setVerifyingId] = useState<string | null>(null);
  const [verifyMap, setVerifyMap] = useState<Record<string, LinkVerifyReport>>({});
  const [verifyError, setVerifyError] = useState<string>("");

  const [projectAudit, setProjectAudit] = useState<ProjectAuditResponse | null>(null);
  const [auditDrawer, setAuditDrawer] = useState<AuditDrawerRequest | null>(null);

  useEffect(() => {
    saveViewPreference("pv_sidebar_width", String(sidebarWidth));
  }, [sidebarWidth]);

  useEffect(() => {
    saveViewPreference("pv_sidebar_right", sidebarOnRight ? "1" : "0");
  }, [sidebarOnRight]);

  useEffect(() => {
    saveViewPreference("pv_module_layout_v1", JSON.stringify(modLayout));
  }, [modLayout]);

  useEffect(() => {
    setAuditDrawer(null);
    setProjectAudit(null);
    if (!current || !backendOnline) return;
    let cancelled = false;
    fetchProjectAudit(current.id)
      .then(res => {
        if (!cancelled) setProjectAudit(res);
      })
      .catch(() => {
        if (!cancelled) setProjectAudit(null);
      });
    return () => {
      cancelled = true;
    };
  }, [current?.id, backendOnline]);

  const handleStartSplitDrag = (e: React.MouseEvent) => {
    e.preventDefault();
    draggingSplitRef.current = true;
    const startX = e.clientX;
    const startWidth = sidebarWidth;

    const onMove = (ev: MouseEvent) => {
      if (!draggingSplitRef.current) return;
      const delta = sidebarOnRight ? startX - ev.clientX : ev.clientX - startX;
      const next = Math.max(240, Math.min(640, startWidth + delta));
      setSidebarWidth(next);
    };
    const onUp = () => {
      draggingSplitRef.current = false;
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const toggleCollapse = (id: ModuleId) => {
    setModLayout(prev => ({
      ...prev,
      collapsed: { ...prev.collapsed, [id]: !prev.collapsed[id] }
    }));
  };

  const toggleHalfWidth = (id: ModuleId) => {
    setModLayout(prev => ({
      ...prev,
      halfWidth: { ...prev.halfWidth, [id]: !prev.halfWidth[id] }
    }));
  };

  const handleDropModule = (targetId: ModuleId) => {
    if (!draggedMod || draggedMod === targetId) {
      setDraggedMod(null);
      setDragOverMod(null);
      return;
    }
    setModLayout(prev => {
      const nextOrder = prev.order.filter(x => x !== draggedMod);
      const targetIdx = nextOrder.indexOf(targetId);
      nextOrder.splice(targetIdx, 0, draggedMod);
      return { ...prev, order: nextOrder };
    });
    setDraggedMod(null);
    setDragOverMod(null);
  };

  const resetWorkspaceLayout = () => {
    setSidebarWidth(370);
    setSidebarOnRight(false);
    setModLayout(DEFAULT_MODULE_LAYOUT);
  };

  const openAudit = (focusClaim?: string) => {
    if (!current) return;
    const base = archiveAudit(current);
    const extraction: AuditClaim[] = (projectAudit?.aiAudits ?? []).map((event, index) => ({
      id: "extract-" + index,
      label: "自动抽取核验",
      value: event.status,
      detail: [
        "执行模型 " + event.activeProvider,
        event.attemptedProviders.join(" → "),
        event.acceptedFields.length ? "通过 " + event.acceptedFields.join("；") : "",
        event.rejectedHallucinations.length ? "未采信 " + event.rejectedHallucinations.join("；") : ""
      ].filter(Boolean).join("\n"),
      status: event.rejectedHallucinations.length ? "review" : undefined
    }));
    const verifications: AuditClaim[] = (verifyMap[current.id]?.results ?? []).map((result, index) => ({
      id: "verify-" + index,
      label: "外链复检 " + (index + 1),
      value: result.detail,
      detail: result.hasLocalSnapshot ? "已留存本地快照" : "未留存可读快照",
      evidence: current.sources[index] ? [current.sources[index].url] : []
    }));
    setAuditDrawer({ ...base, claims: [...base.claims ?? [], ...extraction, ...verifications],
      initialTab: focusClaim ? "claims" : "sources", focusClaim });
  };

  if (records.length === 0) {
    return (
      <div className="flex-1 flex items-center justify-center p-12 text-center">
        <div className="max-w-md space-y-2">
          <h2 className="text-lg font-bold text-[var(--pv-text)]">当前筛选或日期条件下暂无匹配情报</h2>
          <p className="text-xs text-[var(--pv-text-muted)] leading-relaxed">
            可切换顶部日期/区域筛选、清空搜索词，或在上方指令舱直接发起全网采集。
          </p>
        </div>
      </div>
    );
  }

  const candidateSidebar = (
    <aside
      style={{ width: `${sidebarWidth}px` }}
      className="shrink-0 min-w-[240px] max-w-[640px] bg-[var(--pv-bg-elevated)] overflow-y-auto divide-y divide-[var(--pv-border)] flex flex-col"
    >
      <div className="px-3.5 py-2 bg-[var(--pv-surface-subtle)] border-b border-[var(--pv-border)] flex items-center justify-between text-xs shrink-0">
        <span className="font-semibold text-[var(--pv-text-secondary)]">
          情报列表 ({records.length}) · 边线可拖拽拉宽
        </span>
        <button
          type="button"
          onClick={() => setSidebarOnRight(v => !v)}
          title="左右互换列表与详情面板位置"
          className="px-2 py-0.5 rounded bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1"
        >
          <IconSwap className="w-3 h-3 rotate-90" />
          左右互换
        </button>
      </div>

      <div className="flex-1 overflow-y-auto divide-y divide-[var(--pv-border)]">
        {records.map(r => {
          const active = current?.id === r.id;
          const inCompare = compareIds.includes(r.id);
          const dateBadge = r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt;
          return (
            <div
              key={r.id}
              onClick={() => onSelect(r.id)}
              className={`p-3.5 cursor-pointer transition-colors ${
                active ? "bg-[var(--pv-surface-selected)]" : "hover:bg-[var(--pv-surface-subtle)]"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 min-w-0">
                  <button
                    type="button"
                    onClick={e => { e.stopPropagation(); onSelect(r.id); }}
                    aria-pressed={active}
                    className="font-bold text-sm truncate text-left text-[var(--pv-text)]"
                  >{r.name}</button>
                  <span className="px-1.5 py-0.5 rounded text-xs mono border border-[var(--pv-border)] bg-[var(--pv-surface)] text-[var(--pv-text-secondary)] shrink-0">
                    {r.region === "cn" ? "CN" : "INTL"}
                  </span>
                </div>
                <ProjectVitality value={r.vitality} />
              </div>

              <p className="text-xs text-[var(--pv-text-muted)] mt-1 line-clamp-1">
                {r.subtitle || r.summary || "已核验网页档案"}
              </p>

              <div className="mt-2 flex items-center justify-between gap-2 text-xs">
                <span
                  title={[r.award.shortEvent || r.award.event, r.award.tier].filter(Boolean).join(" · ") || "通用技术情报"}
                  className="inline-flex items-center gap-1 min-w-0 px-2 py-0.5 rounded border border-[var(--pv-award-border)] bg-[var(--pv-award-bg)] text-[var(--pv-award-fg)] font-semibold"
                >
                  <IconAward />
                  <span className="truncate">
                    {[r.award.shortEvent || r.award.event, r.award.tier].filter(Boolean).join(" · ") || "通用技术情报"}
                  </span>
                </span>

                <div className="flex items-center gap-1.5 shrink-0">
                  {dateBadge ? <span className="mono text-[var(--pv-text-muted)]"><BusinessDate value={dateBadge} /></span> : null}
                  <span className="mono text-[var(--pv-text-secondary)] inline-flex items-center gap-1">
                    <IconStar />
                    {r.github.url ? r.github.stars.toLocaleString() : "—"}
                  </span>
                  <button
                    type="button"
                    onClick={e => {
                      e.stopPropagation();
                      onToggleCompare(r.id);
                    }}
                    className={`px-2 py-0.5 rounded border text-xs font-medium transition-colors ${
                      inCompare
                        ? "bg-[var(--pv-primary-soft)] border-[var(--pv-primary)] text-[var(--pv-primary-soft-fg)]"
                        : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
                    }`}
                  >
                    {inCompare ? "对比中" : "+对比"}
                  </button>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </aside>
  );

  const resizeSash = (
    <div
      role="separator"
      aria-orientation="vertical"
      title="按住左右拖动调整分栏宽度（双击恢复默认宽度）"
      onMouseDown={handleStartSplitDrag}
      onDoubleClick={() => setSidebarWidth(370)}
      className="w-1.5 shrink-0 cursor-col-resize bg-[var(--pv-border)] hover:bg-[var(--pv-primary)] transition-colors flex items-center justify-center"
    />
  );

  const renderModuleBody = (modId: ModuleId) => {
    if (!current) return null;

    if (modId === "telemetry") {
      return (
        <div className="p-4 space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1.5 min-w-0 flex-1">
              <div className="flex items-center gap-2.5 flex-wrap">
                <h2 className="text-2xl font-bold tracking-tight text-[var(--pv-text)]">{current.name}</h2>
                <span className="px-2 py-0.5 rounded bg-[var(--pv-surface-subtle)] border border-[var(--pv-border)] text-xs mono text-[var(--pv-text-secondary)]">
                  {current.regionLabel}
                </span>
                {current.github.license ? (
                  <span className="px-2 py-0.5 rounded bg-[var(--pv-surface-subtle)] border border-[var(--pv-border)] text-xs mono text-[var(--pv-text-secondary)]">
                    {current.github.license}
                  </span>
                ) : null}
                <EvidenceBadge count={evidenceCount(archiveAudit(current).evidence ?? [])}
                  onClick={() => openAudit()} />
              </div>
              {current.award.tier && <p className="text-sm font-semibold text-[var(--pv-award-fg)]">
                {[current.award.event || current.award.shortEvent, current.award.tier].filter(Boolean).join(" · ")}
              </p>}
              {Boolean(current.repositoryCandidates?.length) && <details className="text-sm">
                <summary className="cursor-pointer">仓库关联与用途</summary>
                <ul className="space-y-1 pt-1">
                  {current.repositoryCandidates?.map(candidate => <li key={candidate.url}>
                    <span>{repositoryRoleLabels[candidate.role]} · {candidate.status === "matched" ? "匹配" : candidate.reason}</span>
                    {businessLink(candidate.url) && <a href={businessLink(candidate.url)} target="_blank" rel="noopener noreferrer"
                      className="ml-2 text-[var(--pv-link)] underline">{candidate.url}</a>}
                  </li>)}
                </ul>
              </details>}
              <ProjectEvidenceDates {...current} />
              <p className="text-sm text-[var(--pv-text-secondary)] leading-relaxed">
                {current.summaryOrigin === "model_summary" && <span className="mr-2 text-xs text-[var(--pv-text-muted)]">模型概括</span>}
                {businessText(current.summary)}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {backendOnline && onOpenDiligence && (
                <button type="button" onClick={() => onOpenDiligence(current)}
                  className="px-3 py-1.5 rounded-lg border border-[var(--pv-border)] bg-[var(--pv-surface-subtle)] text-xs font-semibold text-[var(--pv-link)] hover:underline">项目尽调与跟进</button>
              )}
              {backendOnline && current.section === "awards" && onOpenResearch && (
                <button
                  type="button"
                  onClick={() => onOpenResearch(current)}
                  className="px-3 py-1.5 rounded-lg border border-[var(--pv-border)] text-xs font-semibold inline-flex items-center gap-1.5 bg-[var(--pv-surface-subtle)] text-[var(--pv-link)] hover:underline"
                >
                  <IconShield /> 投研证据
                </button>
              )}
              <button
                type="button"
                onClick={() => onToggleCompare(current.id)}
                className={`px-3 py-1.5 rounded-lg border text-xs font-semibold inline-flex items-center gap-1.5 transition-colors ${
                  compareIds.includes(current.id)
                    ? "bg-[var(--pv-primary-soft)] border-[var(--pv-primary)] text-[var(--pv-primary-soft-fg)]"
                    : "bg-[var(--pv-surface-subtle)] border-[var(--pv-border)] text-[var(--pv-text)]"
                }`}
              >
                {compareIds.includes(current.id) ? <IconCheck /> : null}
                {compareIds.includes(current.id) ? "已入横向对比" : "加入横向对比"}
              </button>

              {businessLink(current.github.url) ? (
                <a
                  href={businessLink(current.github.url)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="px-3 py-1.5 rounded-lg bg-[var(--pv-primary)] hover:bg-[var(--pv-primary-hover)] text-[var(--pv-primary-fg)] text-xs font-semibold inline-flex items-center gap-1.5 transition-colors"
                >
                  <IconGithub />
                  打开代码库
                  <IconExternal />
                </a>
              ) : null}
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-3 border-t border-[var(--pv-border)] text-xs">
            <div>
              <span className="text-[var(--pv-text-muted)] block">公开星标与动量</span>
              <span className="mono text-base font-bold text-[var(--pv-text)] mt-0.5 block">
                {current.github.url ? (
                  <>
                    {current.github.stars.toLocaleString()}
                    {current.github.starsDelta ? (
                      <span className="text-xs font-semibold text-[var(--pv-verified-fg)] ml-1">
                        ({current.github.starsDelta})
                      </span>
                    ) : null}
                  </>
                ) : (
                  <span className="text-sm font-medium text-[var(--pv-text-muted)]">暂未关联仓库</span>
                )}
              </span>
            </div>
            <div>
              <span className="text-[var(--pv-text-muted)] block">派生仓 / 未关闭议题</span>
              <span className="mono text-base font-bold text-[var(--pv-text)] mt-0.5 block">
                {current.github.url ? `${current.github.forks} / ${current.github.issues}` : "—"}
              </span>
            </div>
            <div>
              <span className="text-[var(--pv-text-muted)] block">代码归属与赛后结论</span>
              <ProjectVitality value={current.vitality} />
            </div>
            <div>
              <span className="text-[var(--pv-text-muted)] block">技术栈</span>
              <span className="mono text-xs font-medium text-[var(--pv-text-secondary)] mt-0.5 block">
                {current.github.stack.length > 0 ? current.github.stack.join(" · ") : "—"}
              </span>
            </div>
          </div>
        </div>
      );
    }

    if (modId === "ledger") {
      const pending = legacyMetricCount(current);
      return <div className="p-4">
        {current.metrics.length ? <div className="decision-metrics">
          {current.metrics.map((metric, index) => metric.evidence?.status === "matched" && (
            <button key={index} type="button" aria-haspopup="dialog" onClick={() => openAudit(String(index))}>
              <span>{businessText(metricLabel(metric))}</span><strong>{businessText(metric.value)}</strong>
            </button>
          ))}
        </div> : <button type="button" className="executive-button" onClick={() => openAudit()}>查看溯源凭证</button>}
        {pending > 0 && <button type="button" aria-haspopup="dialog" onClick={() => openAudit()}
          className="mt-2 text-xs text-[var(--pv-text-muted)] hover:underline">{pending} 项旧版指标待复核</button>}
      </div>;
    }

    if (modId === "audit") {
      return <div className="p-4 flex flex-wrap gap-2">
        <button type="button" className="executive-button" onClick={() => openAudit("extract-0")}>查看逐项核验</button>
        <button type="button" className="executive-button" onClick={onOpenGlobalAudit}><IconAuditLog />运行审计记录</button>
      </div>;
    }

    if (modId === "sources") {
      const report = verifyMap[current.id];
      return (
        <div className="p-4 space-y-2.5 text-xs">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[var(--pv-text-muted)]">共 {current.sources.length} 条真实公网链接</span>
            <button
              type="button"
              disabled={verifyingId === current.id}
              onClick={async () => {
                setVerifyError("");
                if (!backendOnline) {
                  setVerifyError("连接内置引擎后可实时复检公网外链存活状态。");
                  return;
                }
                setVerifyingId(current.id);
                try {
                  const report = await verifyProjectLinks(current.id);
                  setVerifyMap(prev => ({ ...prev, [current.id]: report }));
                } catch {
                  setVerifyError("复检请求失败，请检查网络连接。");
                } finally {
                  setVerifyingId(null);
                }
              }}
              className="px-2.5 py-1 rounded-md bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] font-semibold text-[var(--pv-link)] hover:bg-[var(--pv-surface-subtle)] disabled:opacity-50"
            >
              {verifyingId === current.id ? "正在复检..." : "复检原链存活"}
            </button>
          </div>

          {verifyError ? <div className="text-[var(--pv-text-muted)]">{verifyError}</div> : null}

          {report ? (
            <div className="p-2 rounded-lg bg-[var(--pv-surface-subtle)] text-[var(--pv-text-secondary)] mono">
              复检结果：{report.aliveCount} 条在线，{report.deadCount} 条未能读取。可读取本地快照 {report.results.filter(item => item.hasLocalSnapshot).length}/{report.results.length} 条。
            </div>
          ) : null}

          <div className="flex flex-wrap gap-2">
            {Array.from(new Set(current.sources.map(source => businessLink(source.url)).filter(Boolean))).slice(0, 2)
              .map((url, index) => <a key={url} href={url} target="_blank" rel="noopener noreferrer" className="executive-button">
                {index === 0 ? "公开原文" : "补充出处"}<IconExternal />
              </a>)}
            {report && <button type="button" className="executive-button" onClick={() => openAudit("verify-0")}>查看复检明细</button>}
          </div>
        </div>
      );
    }

    // notes
    return (
      <div className="p-4 flex flex-col justify-between gap-2.5 text-xs">
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[var(--pv-text-muted)]">可记录借鉴点或质疑备注（导出时自动附带）</span>
            {editingNoteId !== current.id ? (
              <button
                type="button"
                onClick={() => {
                  setNoteError("");
                  setEditingNoteId(current.id);
                  setNoteDraft(current.curation?.notes || "");
                }}
                className="font-semibold text-[var(--pv-link)] hover:underline"
              >
                编辑批注
              </button>
            ) : null}
          </div>
          {editingNoteId === current.id ? (
            <div className="space-y-2">
              {noteError && <p role="alert">{noteError}</p>}
              <textarea
                rows={3}
                value={noteDraft}
                onChange={e => setNoteDraft(e.target.value)}
                placeholder="记录该项目可借鉴的数据管道、架构亮点或核验备注..."
                className="w-full p-2.5 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-xs text-[var(--pv-text)]"
              />
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setEditingNoteId(null)}
                  className="px-2.5 py-1 rounded border border-[var(--pv-border)] text-[var(--pv-text-muted)]"
                >
                  取消
                </button>
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      await onSaveNotes(current.id, noteDraft);
                      setEditingNoteId(null);
                    } catch {
                      setNoteError("批注未保存，请检查本地引擎后重试。");
                    }
                  }}
                  className="px-3 py-1 rounded bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold"
                >
                  保存批注
                </button>
              </div>
            </div>
          ) : (
            <p className="text-[var(--pv-text-secondary)] leading-relaxed">
              {current.curation?.notes || "暂无批注。点击“编辑批注”可随时记录你的研究心得。"}
            </p>
          )}
        </div>
      </div>
    );
  };

  const detailWorkbench = (
    <section className="flex-1 min-w-0 p-4 sm:p-5 bg-[var(--pv-bg)] overflow-y-auto">
      {!current ? null : (
        <div className="max-w-6xl mx-auto space-y-3">
          {/* Draggable / Resizable Workspace Control Strip */}
          <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-[var(--pv-text-muted)]">
            <span></span>
            <button
              type="button"
              onClick={resetWorkspaceLayout}
              className="px-2.5 py-1 rounded-md bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] font-medium"
            >
              恢复默认布局
            </button>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-12 gap-3.5 items-start">
            {modLayout.order.map(modId => {
              const isCollapsed = modLayout.collapsed[modId];
              const isHalf = modLayout.halfWidth[modId];
              const isDragTarget = dragOverMod === modId && draggedMod !== modId;
              return (
                <div
                  key={modId}
                  draggable
                  onDragStart={() => setDraggedMod(modId)}
                  onDragOver={e => {
                    e.preventDefault();
                    if (dragOverMod !== modId) setDragOverMod(modId);
                  }}
                  onDrop={() => handleDropModule(modId)}
                  onDragEnd={() => {
                    setDraggedMod(null);
                    setDragOverMod(null);
                  }}
                  className={`${
                    isHalf ? "md:col-span-6" : "md:col-span-12"
                  } rounded-xl bg-[var(--pv-surface)] border transition-all overflow-hidden ${
                    isDragTarget ? "border-[var(--pv-primary)] ring-2 ring-[var(--pv-primary)]" : "border-[var(--pv-border)]"
                  }`}
                >
                  {/* Draggable & Collapsible Module Header */}
                  <div className="px-3.5 py-2 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span
                        title="按住拖拽自由移动此面板位置"
                        className="cursor-grab active:cursor-grabbing text-[var(--pv-text-muted)] hover:text-[var(--pv-text)] p-0.5"
                      >
                        <IconGrip />
                      </span>
                      <button
                        type="button"
                        onClick={() => toggleCollapse(modId)}
                        className="text-xs font-bold text-[var(--pv-text)] truncate text-left hover:text-[var(--pv-link)]"
                      >
                        {MODULE_TITLES[modId]}
                      </button>
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0 text-xs">
                      <button
                        type="button"
                        onClick={() => toggleHalfWidth(modId)}
                        className="hidden md:inline-block px-2 py-0.5 rounded bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
                      >
                        {isHalf ? "全宽" : "半宽"}
                      </button>
                      <button
                        type="button"
                        onClick={() => toggleCollapse(modId)}
                        className="px-2 py-0.5 rounded bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1"
                      >
                        <IconChevronDown
                          className={`w-3.5 h-3.5 transition-transform ${isCollapsed ? "-rotate-90" : ""}`}
                        />
                        {isCollapsed ? "展开" : "折叠"}
                      </button>
                    </div>
                  </div>

                  {!isCollapsed ? renderModuleBody(modId) : null}
                </div>
              );
            })}
          </div>
        </div>
      )}

      <AuditEvidenceDrawer request={auditDrawer} onClose={() => setAuditDrawer(null)} />
    </section>
  );

  return (
    <div className="flex-1 flex min-h-0 overflow-hidden">
      {sidebarOnRight ? (
        <>
          {detailWorkbench}
          {resizeSash}
          {candidateSidebar}
        </>
      ) : (
        <>
          {candidateSidebar}
          {resizeSash}
          {detailWorkbench}
        </>
      )}
    </div>
  );
};
