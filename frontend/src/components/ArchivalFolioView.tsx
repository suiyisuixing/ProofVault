import React, { useState } from "react";
import type { IntelligenceRecord } from "../types/intelligence";
import { AuditEvidenceDrawer, type AuditDrawerRequest } from "./AuditEvidenceDrawer";
import { archiveAudit, businessLink, businessText, EvidenceBadge, evidenceCount, legacyMetricCount, LicenseBadge, metricLabel, VitalityBadge } from "./ExecutiveEvidence";
import { IconCheck, IconExternal, IconStar } from "./Icons";
import { ProjectEvidenceDates } from "./ProjectEvidenceDates";

interface Props {
  records: IntelligenceRecord[];
  onSelectToLedger: (id: string) => void;
  compareIds: string[];
  onToggleCompare: (id: string) => void;
  onOpenResearch?: (record: IntelligenceRecord) => void;
  onOpenDiligence?: (record: IntelligenceRecord) => void;
}

function archiveLinks(record: IntelligenceRecord) {
  const refs = [
    ["开源代码仓", businessLink(record.github.url || record.paper?.codeUrl)],
    ["论文原文", businessLink(record.paper?.absUrl || record.paper?.pdfUrl)],
    ["赛事获奖公告", record.section === "awards"
      ? businessLink(record.sources.find(source => /获奖(公告|名单|结果)/.test(source.title) && businessLink(source.url))?.url)
      : undefined],
    ["演示视频", businessLink(record.videoUrl)],
    ["原文出处", businessLink(record.sources.find(source => businessLink(source.url))?.url)]
  ] as const;
  const picked = new Map<string, string>();
  for (const [label, url] of refs) if (url && !picked.has(url)) picked.set(url, label);
  return [...picked].slice(0, 3);
}

export const ArchivalFolioView: React.FC<Props> = ({
  records, onSelectToLedger, compareIds, onToggleCompare, onOpenResearch, onOpenDiligence
}) => {
  const [audit, setAudit] = useState<AuditDrawerRequest | null>(null);

  if (records.length === 0) {
    return <div className="flex-1 flex items-center justify-center p-12 text-center">
      <div className="max-w-md space-y-2">
        <h2 className="text-lg font-bold text-[var(--pv-text)]">当前筛选暂无档案</h2>
        <p className="text-xs text-[var(--pv-text-muted)]">可以调整筛选条件，或从线索发现流查找项目。</p>
      </div>
    </div>;
  }

  return (
    <div className="flex-1 overflow-y-auto p-5 bg-[var(--pv-bg)]">
      <div className="executive-page grid grid-cols-1 gap-4 md:grid-cols-2">
        {records.map(record => {
          const inCompare = compareIds.includes(record.id);
          const evidence = archiveAudit(record);
          const pending = legacyMetricCount(record);
          const award = [record.award.event || record.award.shortEvent, record.award.tier].filter(Boolean).join(" · ");
          const context = [award, record.award.track || record.topic, record.award.org].filter(Boolean).join(" · ");
          const archivedRepo = businessLink(record.github.url);
          const canLinkStars = archivedRepo && Number.isFinite(record.github.stars);
          return (
            <article key={record.id} className="executive-card flex flex-col gap-4 p-4 sm:p-5">
              <header className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <h3>
                    <button type="button" onClick={() => onOpenDiligence ? onOpenDiligence(record) : onSelectToLedger(record.id)}
                      className="break-words text-left text-lg font-bold tracking-tight text-[var(--pv-text)] hover:text-[var(--pv-link)]">
                      {businessText(record.name)}
                    </button>
                  </h3>
                  {context && <p className="mt-1 text-sm text-[var(--pv-text-secondary)]">{businessText(context)}</p>}
                </div>
                <button type="button" onClick={() => onToggleCompare(record.id)} aria-pressed={inCompare}
                  className={`executive-chip shrink-0 ${inCompare ? "is-positive" : ""}`}>
                  {inCompare && <IconCheck />}{inCompare ? "已入对比" : "加入对比"}
                </button>
              </header>
              <div className="flex flex-wrap gap-2">
                {record.vitality && <VitalityBadge value={record.vitality} />}
                {archivedRepo && <LicenseBadge license={record.github.license} />}
                <EvidenceBadge count={evidenceCount(evidence.evidence ?? [])}
                  onClick={() => setAudit(evidence)} />
              </div>
              {record.summary && <p className="text-sm leading-relaxed text-[var(--pv-text-secondary)]">
                {record.summaryOrigin === "model_summary" && <span className="mr-2 text-xs text-[var(--pv-text-muted)]">模型概括</span>}
                {businessText(record.summary)}
              </p>}
              {Boolean(record.github.stack?.length) && <div className="text-xs text-[var(--pv-text-secondary)]">
                技术栈 <span className="font-medium">{record.github.stack.slice(0, 5).map(businessText).join(" / ")}</span>
              </div>}
              <ProjectEvidenceDates {...record} />
              {(record.metrics.length > 0 || pending > 0 || canLinkStars) && <div className="flex flex-wrap gap-3 text-sm">
                {record.metrics.slice(0, 4).map((metric, index) => metric.evidence?.status === "matched" && <button key={`${metric.label}-${index}`} type="button"
                  aria-haspopup="dialog" onClick={() => setAudit({ ...evidence, focusClaim: String(index) })}
                  className="text-left text-[var(--pv-text-secondary)] hover:underline">
                  {businessText(metricLabel(metric))} <strong className="text-[var(--pv-text)]">{businessText(metric.value)}</strong>
                </button>)}
                {pending > 0 && <button type="button" aria-haspopup="dialog" onClick={() => setAudit(evidence)}
                  className="text-xs text-[var(--pv-text-muted)] hover:underline">{pending} 项旧版指标待复核</button>}
                {canLinkStars && <button type="button" aria-haspopup="dialog" className="inline-flex items-center gap-1 text-[var(--pv-link)] hover:underline"
                  onClick={() => setAudit({ ...evidence, initialTab: "sources",
                    focusEvidence: record.sources.find(source => /api\.github\.com\/repos\//i.test(source.url))?.url })}>
                  <IconStar /> {record.github.stars.toLocaleString()} 星标
                </button>}
              </div>}
              <footer className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-[var(--pv-border)] pt-3 text-xs font-semibold">
                {archiveLinks(record).map(([url, label]) => <a key={url} href={url}
                  className="inline-flex items-center gap-1 text-[var(--pv-link)] hover:underline" target="_blank" rel="noopener noreferrer">
                  {label}<IconExternal />
                </a>)}
                {record.section === "awards" && onOpenResearch && <button type="button"
                  className="text-[var(--pv-link)] hover:underline" onClick={() => onOpenResearch(record)}>投研证据</button>}
                <button type="button" aria-haspopup="dialog" className="text-[var(--pv-link)] hover:underline"
                  onClick={() => setAudit(evidence)}>对账详情</button>
              </footer>
            </article>
          );
        })}
      </div>
      <AuditEvidenceDrawer request={audit} onClose={() => setAudit(null)} />
    </div>
  );
};
