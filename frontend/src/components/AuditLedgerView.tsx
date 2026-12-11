import React, { useEffect, useRef, useState } from "react";
import {
  IntelligenceRecord,
  LinkVerifyReport,
  ProjectAuditResponse,
  RawSnapshotView
} from "../types/intelligence";
import { saveViewPreference, fetchProjectAudit, fetchRawSnapshot, verifyProjectLinks } from "../services/apiClient";
import {
  IconAuditLog,
  IconAward,
  IconCheck,
  IconChevronDown,
  IconClose,
  IconExternal,
  IconGithub,
  IconGrip,
  IconPulse,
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
  telemetry: "项目核心档案与代码工程遥测",
  ledger: "逐项声明与原网页铁证对账单 (Claim ↔ Source Proof)",
  audit: "公开可视化证据：爬取链路、原始快照与 AI 防幻觉核验记录",
  sources: "完整交叉印证链接库与实时存活复检",
  notes: "个人研读与借鉴批注"
};

export const AuditLedgerView: React.FC<Props> = ({
  records,
  selectedId,
  onSelect,
  compareIds,
  onToggleCompare,
  onSaveNotes,
  backendOnline,
  onOpenGlobalAudit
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
  const [snapshotError, setSnapshotError] = useState("");
  const [noteDraft, setNoteDraft] = useState<string>("");
  const [editingNoteId, setEditingNoteId] = useState<string | null>(null);
  const [verifyingId, setVerifyingId] = useState<string | null>(null);
  const [verifyMap, setVerifyMap] = useState<Record<string, LinkVerifyReport>>({});
  const [verifyError, setVerifyError] = useState<string>("");

  const [projectAudit, setProjectAudit] = useState<ProjectAuditResponse | null>(null);
  const [snapshotModal, setSnapshotModal] = useState<RawSnapshotView | null>(null);
  const [snapshotLoadingUrl, setSnapshotLoadingUrl] = useState<string | null>(null);
  const snapshotRequest = useRef(0);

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
    ++snapshotRequest.current;
    setSnapshotLoadingUrl(null);
    setSnapshotModal(null);
    setSnapshotError("");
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

  const openSnapshotViewer = async (url: string, fallbackQuote: string, snapshotPath?: string) => {
    if (!backendOnline) {
      setSnapshotModal({
        url,
        snapshotPath: snapshotPath || "演示样本快照",
        revisionCount: 1,
        latestText: fallbackQuote
      });
      return;
    }
    const request = ++snapshotRequest.current;
    setSnapshotError("");
    setSnapshotLoadingUrl(url);
    try {
      const raw = await fetchRawSnapshot(url);
      if (request === snapshotRequest.current) setSnapshotModal(raw);
    } catch {
      if (request === snapshotRequest.current) setSnapshotError("快照全文读取失败，请重试或打开原文链接。");
    } finally {
      if (request === snapshotRequest.current) setSnapshotLoadingUrl(null);
    }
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
          const dateBadge = (r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || "").slice(0, 10);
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
                {r.github.url ? (
                  <span
                    className={`mono text-xs px-2 py-0.5 rounded shrink-0 inline-flex items-center gap-1 ${
                      r.github.postAwardActive
                        ? "bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)]"
                        : "bg-[var(--pv-stale-bg)] text-[var(--pv-stale-fg)]"
                    }`}
                  >
                    <IconPulse />
                    {[r.github.postAwardActive ? "活跃" : "停更", r.github.lastCommit].filter(Boolean).join(" · ")}
                  </span>
                ) : (
                  <span className="mono text-xs px-2 py-0.5 rounded shrink-0 bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-muted)]">
                    未关联仓库
                  </span>
                )}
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
                  {dateBadge ? <span className="mono text-[var(--pv-text-muted)]">{dateBadge.slice(5)}</span> : null}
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
                <span className="px-2 py-0.5 rounded bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)] text-xs mono inline-flex items-center gap-1">
                  <IconShield />
                  已归档 {current.sources.length} 条来源
                </span>
              </div>
              <p className="text-sm text-[var(--pv-text-secondary)] leading-relaxed">{current.summary}</p>
            </div>

            <div className="flex items-center gap-2 shrink-0">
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

              {current.github.url ? (
                <a
                  href={current.github.url}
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
              <span className="text-[var(--pv-text-muted)] block">GitHub Stars & 增速</span>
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
              <span className="text-[var(--pv-text-muted)] block">Forks / Open Issues</span>
              <span className="mono text-base font-bold text-[var(--pv-text)] mt-0.5 block">
                {current.github.url ? `${current.github.forks} / ${current.github.issues}` : "—"}
              </span>
            </div>
            <div>
              <span className="text-[var(--pv-text-muted)] block">仓库最近提交</span>
              {current.github.url ? (
                <span
                  className={`mono text-sm font-bold mt-0.5 block ${
                    current.github.postAwardActive ? "text-[var(--pv-verified-fg)]" : "text-[var(--pv-stale-fg)]"
                  }`}
                >
                  {current.github.lastCommit || "未核验"}
                </span>
              ) : (
                <span className="text-xs text-[var(--pv-text-muted)] mt-1 block">待补充仓库链接</span>
              )}
            </div>
            <div>
              <span className="text-[var(--pv-text-muted)] block">自动嗅探技术栈</span>
              <span className="mono text-xs font-medium text-[var(--pv-text-secondary)] mt-0.5 block">
                {current.github.stack.length > 0 ? current.github.stack.join(" · ") : "—"}
              </span>
            </div>
          </div>
        </div>
      );
    }

    if (modId === "ledger") {
      return (
        <div className="divide-y divide-[var(--pv-border)] resize-y overflow-y-auto min-h-[140px]">
          {snapshotError && <p role="alert" className="px-3.5 py-2 text-xs">{snapshotError}</p>}
          <div className="grid grid-cols-1 md:grid-cols-12">
            <div className="md:col-span-5 p-3.5 border-b md:border-b-0 md:border-r border-[var(--pv-border)] bg-[var(--pv-bg-elevated)]">
              <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--pv-award-fg)] px-2 py-0.5 rounded bg-[var(--pv-award-bg)] border border-[var(--pv-award-border)]">
                <IconAward />
                {["赛事荣誉与主源声明", current.award.tier].filter(Boolean).join(" · ")}
              </div>
              <div className="text-sm font-bold text-[var(--pv-text)] mt-1.5">
                {current.award.event || current.award.shortEvent || current.name}
              </div>
              <div className="text-xs text-[var(--pv-text-muted)] mt-0.5">
                {[current.award.year, current.award.track, current.award.org].filter(Boolean).join(" · ") ||
                  "已核验主来源原文快照"}
              </div>
            </div>
            <div className="md:col-span-7 p-3.5 text-xs space-y-1.5">
              {current.sources[0] ? (
                <>
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <span className="px-2 py-0.5 rounded bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)] mono font-medium">
                      {current.sources[0].status}
                    </span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() =>
                          openSnapshotViewer(
                            current.sources[0].url,
                            current.sources[0].quote,
                            current.sources[0].snapshotPath
                          )
                        }
                        className="px-2 py-0.5 rounded bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] font-medium"
                      >
                        {snapshotLoadingUrl === current.sources[0].url ? "读取中..." : "查看本地原始快照全文"}
                      </button>
                      <a
                        href={current.sources[0].url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-[var(--pv-link)] font-semibold hover:underline underline-offset-4 mono"
                      >
                        {current.sources[0].domain}
                        <IconExternal />
                      </a>
                    </div>
                  </div>
                  <p className="text-[var(--pv-text-secondary)] leading-relaxed">{current.sources[0].quote}</p>
                  <div className="text-[var(--pv-text-muted)] mono">
                    来源：{current.sources[0].title} · 抓取时刻：{current.sources[0].fetchedAt}
                  </div>
                </>
              ) : null}
            </div>
          </div>

          {current.metrics.map((m, idx) => {
            const src = current.sources[m.refIdx] || current.sources[0];
            return (
              <div key={`${m.label}-${idx}`} className="grid grid-cols-1 md:grid-cols-12">
                <div className="md:col-span-5 p-3.5 border-b md:border-b-0 md:border-r border-[var(--pv-border)] bg-[var(--pv-bg-elevated)]">
                  <div className="text-xs text-[var(--pv-text-muted)]">已核验量化硬数据 #{idx + 1}</div>
                  <div className="text-xs font-semibold text-[var(--pv-text-secondary)] mt-0.5">{m.label}</div>
                  <div className="text-xl font-bold mono text-[var(--pv-text)] mt-1">{m.value}</div>
                </div>
                <div className="md:col-span-7 p-3.5 text-xs space-y-1.5">
                  {src ? (
                    <>
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-[var(--pv-text)]">
                          [出处 #{m.refIdx + 1}] {src.title}
                        </span>
                        <div className="flex items-center gap-2 shrink-0">
                          <button
                            type="button"
                            onClick={() => openSnapshotViewer(src.url, src.quote, src.snapshotPath)}
                            className="px-2 py-0.5 rounded bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
                          >
                            查原快照
                          </button>
                          <a
                            href={src.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 text-[var(--pv-link)] font-semibold hover:underline mono"
                          >
                            {src.domain}
                            <IconExternal />
                          </a>
                        </div>
                      </div>
                      <p className="text-[var(--pv-text-secondary)] leading-relaxed">{src.quote}</p>
                    </>
                  ) : null}
                </div>
              </div>
            );
          })}
        </div>
      );
    }

    if (modId === "audit") {
      return (
        <div className="p-4 space-y-3 text-xs resize-y overflow-y-auto">
          {snapshotError && <p role="alert">{snapshotError}</p>}
          <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[var(--pv-border)]">
            <span className="text-[var(--pv-text-secondary)]">
              以下完整公开本项目从网页抓取、SHA-256 本地快照落盘到 AI 原文逐字核验的全部原始过程证据：
            </span>
            <button
              type="button"
              onClick={onOpenGlobalAudit}
              className="px-2.5 py-1 rounded-md bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)] font-semibold inline-flex items-center gap-1"
            >
              <IconAuditLog className="w-3.5 h-3.5" />
              打开全局历次运行审计总表
            </button>
          </div>

          {/* Per-Source HTTP & Snapshot Evidence */}
          <div className="space-y-2">
            <div className="font-bold text-[var(--pv-text)]">
              1. 真实网络请求与本地 SHA-256 快照凭证（{current.sources.length} 条已落盘铁证）
            </div>
            {current.sources.map((s, idx) => (
              <div
                key={`${s.url}-${idx}`}
                className="p-2.5 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-1"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-[var(--pv-text)]">
                    证据 #{idx + 1} · HTTP {s.httpCode ?? "未记录"} ({s.status})
                  </span>
                  <div className="flex items-center gap-2">
                    <span className="mono text-[var(--pv-text-muted)]">抓取时间: {s.fetchedAt}</span>
                    <button
                      type="button"
                      onClick={() => openSnapshotViewer(s.url, s.quote, s.snapshotPath)}
                      className="px-2 py-0.5 rounded bg-[var(--pv-surface)] border border-[var(--pv-border)] font-semibold text-[var(--pv-link)]"
                    >
                      查看最新留存快照
                    </button>
                  </div>
                </div>
                <div className="mono text-[var(--pv-text-muted)] break-all">URL: {s.url}</div>
                {s.snapshotPath ? (
                  <div className="mono text-[var(--pv-verified-fg)]">本地快照文件: {s.snapshotPath}</div>
                ) : null}
              </div>
            ))}
          </div>

          {/* AI Extraction & Hallucination Gate Audit */}
          <div className="space-y-2 pt-1">
            <div className="font-bold text-[var(--pv-text)]">2. AI 抽取与防幻觉逐字核验账单</div>
            {projectAudit && projectAudit.aiAudits.length > 0 ? (
              projectAudit.aiAudits.map((a, i) => (
                <div
                  key={i}
                  className="p-2.5 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-1"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-[var(--pv-text)]">
                      执行引擎：{a.activeProvider}（尝试链：{a.attemptedProviders.join(" → ")}）
                    </span>
                    <span className="mono px-2 py-0.5 rounded bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)]">
                      {a.status}
                    </span>
                  </div>
                  {a.acceptedFields.length > 0 ? (
                    <div className="text-[var(--pv-verified-fg)]">
                      核验通过字段：{a.acceptedFields.join("；")}
                    </div>
                  ) : null}
                  {a.rejectedHallucinations.length > 0 ? (
                    <div className="text-[var(--pv-stale-fg)]">
                      防幻觉闸门拦截剔除：{a.rejectedHallucinations.join("；")}
                    </div>
                  ) : (
                    <div className="text-[var(--pv-text-muted)]">本次审计未记录被拒绝的字段。</div>
                  )}
                </div>
              ))
            ) : (
              <div className="p-2.5 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)]">
                当前没有可显示的 AI 抽取审计明细。
              </div>
            )}
          </div>
        </div>
      );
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

          <div className="space-y-2">
            {current.sources.map((s, idx) => (
              <div
                key={`${s.url}-${idx}`}
                className="p-2.5 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] flex items-center justify-between gap-2"
              >
                <div className="min-w-0">
                  <div className="font-semibold text-[var(--pv-text)] truncate">
                    #{idx + 1} {s.title}
                  </div>
                  <div className="mono text-[var(--pv-text-muted)] truncate mt-0.5">{s.url}</div>
                  {report?.results[idx] && (
                    <div className="text-[var(--pv-text-secondary)] mt-1">
                      {report.results[idx].detail} · {report.results[idx].hasLocalSnapshot ? "本地快照可读" : "无可读本地快照"}
                    </div>
                  )}
                </div>
                <a
                  href={s.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="px-2.5 py-1 rounded-md bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-link)] font-semibold inline-flex items-center gap-1 shrink-0 hover:bg-[var(--pv-surface-subtle)]"
                >
                  原网页
                  <IconExternal />
                </a>
              </div>
            ))}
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
        <div className="text-[var(--pv-text-muted)] pt-2 border-t border-[var(--pv-border)]">
          工程状态备注：{current.github.vitalityNote}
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
            <span>提示：按住任意框体左上角「拖拽把手」可自由上下/并排移动位置；点击标题右侧可折叠或切换全宽/半宽。</span>
            <button
              type="button"
              onClick={resetWorkspaceLayout}
              className="px-2.5 py-1 rounded-md bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] font-medium"
            >
              重置默认框体布局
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

      {/* Raw Local Snapshot Verbatim Evidence Modal */}
      {snapshotModal ? (
        <div
          className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4"
          onClick={() => setSnapshotModal(null)}
        >
          <div
            className="w-full max-w-3xl rounded-2xl bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] overflow-hidden"
            onClick={e => e.stopPropagation()}
          >
            <header className="px-5 py-3 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex items-center justify-between gap-2">
              <div className="min-w-0">
                <h3 className="text-sm font-bold text-[var(--pv-text)]">{backendOnline ? "该网址最新留存的抓取快照" : "演示样本引文"}</h3>
                <div className="text-xs mono text-[var(--pv-text-muted)] truncate mt-0.5">
                  {snapshotModal.url} · {snapshotModal.snapshotPath}（共 {snapshotModal.revisionCount} 个历史版本）
                </div>
              </div>
              <button
                type="button"
                onClick={() => setSnapshotModal(null)}
                aria-label="关闭项目快照"
                className="p-1.5 rounded-lg text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
              >
                <IconClose />
              </button>
            </header>
            <div className="p-5 max-h-[70vh] overflow-y-auto">
              <pre className="whitespace-pre-wrap break-words text-xs mono text-[var(--pv-text-secondary)] bg-[var(--pv-bg-elevated)] p-4 rounded-xl border border-[var(--pv-border)] leading-relaxed">
                {snapshotModal.latestText}
              </pre>
            </div>
          </div>
        </div>
      ) : null}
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
