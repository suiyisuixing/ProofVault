import React, { useRef, useState } from "react";
import { IntelligenceRecord } from "../types/intelligence";
import { IconChevronDown, IconClose, IconDownload, IconStar } from "./Icons";
import { AuditEvidenceDrawer, type AuditDrawerRequest } from "./AuditEvidenceDrawer";
import { archiveAudit, businessLink, businessText, EvidenceBadge, evidenceCount, legacyMetricCount, metricLabel, VitalityBadge } from "./ExecutiveEvidence";
import { BusinessDate } from "./ProjectEvidenceDates";

interface Props {
  comparedRecords: IntelligenceRecord[];
  onRemove: (id: string) => void;
  onClear: () => void;
  onExport: (format: "markdown" | "csv" | "json") => void;
}

export const ComparisonTray: React.FC<Props> = ({ comparedRecords, onRemove, onClear, onExport }) => {
  const [expandedMatrix, setExpandedMatrix] = useState(false);
  const [collapsedTray, setCollapsedTray] = useState(false);
  const [trayHeight, setTrayHeight] = useState<number>(175);
  const draggingRef = useRef(false);
  const [audit, setAudit] = useState<AuditDrawerRequest | null>(null);
  const showAudit = (record: IntelligenceRecord, focusClaim?: string) => {
    const proof = archiveAudit(record);
    setAudit({ ...proof, focusClaim, initialTab: focusClaim ? "claims" : "sources" });
  };

  if (comparedRecords.length === 0) return null;

  const startResizeTray = (e: React.MouseEvent) => {
    e.preventDefault();
    draggingRef.current = true;
    const startY = e.clientY;
    const startH = trayHeight;
    const onMove = (ev: MouseEvent) => {
      if (!draggingRef.current) return;
      const next = Math.max(120, Math.min(440, startH + (startY - ev.clientY)));
      setTrayHeight(next);
      setCollapsedTray(false);
    };
    const onUp = () => {
      draggingRef.current = false;
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  return (
    <footer className="bg-[var(--pv-bg-elevated)] border-t border-[var(--pv-border-strong)] shrink-0 flex flex-col">
      {/* Drag-to-Resize Top Border Sash */}
      <div
        role="separator"
        aria-orientation="horizontal"
        title="上下拖动可自由拉高或压低横向对比台"
        onMouseDown={startResizeTray}
        className="h-1.5 cursor-row-resize bg-[var(--pv-border)] hover:bg-[var(--pv-primary)] transition-colors"
      />

      <div
        style={!collapsedTray ? { maxHeight: `${trayHeight}px` } : undefined}
        className="px-4 py-2.5 overflow-y-auto"
      >
        <div className="max-w-[1440px] mx-auto space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <button
                type="button"
                onClick={() => setCollapsedTray(v => !v)}
                className="text-xs font-bold text-[var(--pv-text)] inline-flex items-center gap-1"
              >
                <IconChevronDown className={`w-3.5 h-3.5 transition-transform ${collapsedTray ? "rotate-180" : ""}`} />
                项目对比 · {comparedRecords.length} 项
              </button>
              {!collapsedTray ? (
                <button
                  type="button"
                  onClick={() => setExpandedMatrix(v => !v)}
                  className="px-2 py-0.5 rounded bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs font-semibold text-[var(--pv-link)]"
                >
                  {expandedMatrix ? "收起详表" : "展开全字段并排对比"}
                </button>
              ) : null}
              <button
                type="button"
                onClick={onClear}
                className="text-xs text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
              >
                清空
              </button>
            </div>

            <div className="flex items-center gap-2 text-xs">
              <button
                type="button"
                onClick={() => onExport("markdown")}
                className="px-3 py-1 rounded-lg bg-[var(--pv-primary)] hover:bg-[var(--pv-primary-hover)] text-[var(--pv-primary-fg)] font-semibold inline-flex items-center gap-1.5 transition-colors"
              >
                <IconDownload />
                导出对比简报 (.md)
              </button>
              <button
                type="button"
                onClick={() => onExport("csv")}
                className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)] font-medium hover:bg-[var(--pv-surface-subtle)]"
              >
                CSV
              </button>
              <button
                type="button"
                onClick={() => onExport("json")}
                className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)] font-medium hover:bg-[var(--pv-surface-subtle)]"
              >
                JSON
              </button>
            </div>
          </div>

          {!collapsedTray ? (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              {comparedRecords.map(c => (
                <div
                  key={c.id}
                  className="p-2.5 rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="font-bold text-[var(--pv-text)] truncate">{c.name}</span>
                      <button type="button" onClick={() => showAudit(c)} aria-label="核对星标证据" className="text-[var(--pv-verified-fg)] inline-flex items-center gap-1 shrink-0">
                        <IconStar />
                        {c.github.url ? c.github.stars.toLocaleString() : "—"}
                      </button>
                    </div>
                    <button
                      type="button"
                      aria-label={`移除 ${c.name}`}
                      onClick={() => onRemove(c.id)}
                      className="text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
                    >
                      <IconClose className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  <div className="text-[var(--pv-award-fg)] font-semibold truncate">
                    {[c.award.tier, c.award.shortEvent || c.award.event, c.award.year].filter(Boolean).join(" · ") ||
                      c.topic}
                  </div>
                  <div className="text-[var(--pv-text-muted)] mono truncate">
                    {[c.github.license, c.github.stack.slice(0, 3).join(" / ")].filter(Boolean).join(" · ") ||
                      (c.github.url ? c.github.repo : "暂未关联代码仓库")}
                  </div>

                  {c.section === "awards" && <VitalityBadge value={c.vitality} />}
                  {expandedMatrix ? (
                    <div className="pt-2 mt-1.5 border-t border-[var(--pv-border)] space-y-1">
                      <div className="text-[var(--pv-text-secondary)]">
                        最近提交：
                        {c.github.url ? <BusinessDate value={c.github.lastCommitIso || c.github.lastCommit} intent="activity" /> : "暂无关联仓库"}
                      </div>
                      {c.metrics.map((metric, index) => metric.evidence?.status === "matched" && <button key={index} type="button" aria-haspopup="dialog"
                        onClick={() => showAudit(c, String(index))} className="flex justify-between gap-2 w-full text-start">
                        <span>{businessText(metricLabel(metric))}</span><strong>{businessText(metric.value)}</strong>
                      </button>)}
                      {legacyMetricCount(c) > 0 && <button type="button" aria-haspopup="dialog"
                        onClick={() => showAudit(c)} className="text-[var(--pv-text-muted)] hover:underline">旧版指标待复核</button>}
                      {businessLink(c.github.url) && <a href={businessLink(c.github.url)} target="_blank"
                        rel="noopener noreferrer" className="text-[var(--pv-link)] hover:underline">开源代码仓</a>}
                      <EvidenceBadge count={evidenceCount(archiveAudit(c).evidence ?? [])} onClick={() => showAudit(c)} />
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          ) : null}
        </div>
      </div>
      <AuditEvidenceDrawer request={audit} onClose={() => setAudit(null)} />
    </footer>
  );
};
