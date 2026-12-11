import React, { useState } from "react";
import { IntelligenceRecord } from "../types/intelligence";
import { IconAward, IconCheck, IconExternal, IconGithub, IconShield, IconStar } from "./Icons";
import { ProjectEvidenceDates, ProjectVitality } from "./ProjectEvidenceDates";

interface Props {
  records: IntelligenceRecord[];
  onSelectToLedger: (id: string) => void;
  compareIds: string[];
  onToggleCompare: (id: string) => void;
  onOpenResearch?: (record: IntelligenceRecord) => void;
  onOpenDiligence?: (record: IntelligenceRecord) => void;
}

export const ArchivalFolioView: React.FC<Props> = ({
  records,
  onSelectToLedger,
  compareIds,
  onToggleCompare,
  onOpenResearch,
  onOpenDiligence
}) => {
  const [expandedMap, setExpandedMap] = useState<Record<string, boolean>>({});

  const toggleCitations = (id: string) => {
    setExpandedMap(prev => ({ ...prev, [id]: !prev[id] }));
  };

  if (records.length === 0) {
    return (
      <div className="flex-1 flex items-center justify-center p-12 text-center">
        <div className="max-w-md space-y-2">
          <h2 className="text-lg font-bold text-[var(--pv-text)]">当前策展分区下暂无档案</h2>
          <p className="text-xs text-[var(--pv-text-muted)]">请切换顶部分区开关，或发起新课题全网猎取。</p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto p-5 bg-[var(--pv-bg)]">
      <div className="max-w-[1400px] mx-auto grid grid-cols-1 md:grid-cols-2 gap-4">
        {records.map(r => {
          const inCompare = compareIds.includes(r.id);
          const fnOpen = Boolean(expandedMap[r.id]);
          return (
            <article
              key={r.id}
              className="bg-[var(--pv-surface)] border border-[var(--pv-border)] rounded-xl p-4 flex flex-col justify-between gap-3.5"
            >
              <div className="space-y-2.5">
                {/* Folio Header */}
                <div className="flex items-start justify-between gap-2.5">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <button
                        type="button"
                        onClick={() => onSelectToLedger(r.id)}
                        className="text-lg font-bold tracking-tight text-[var(--pv-text)] hover:text-[var(--pv-link)] text-left"
                      >
                        {r.name}
                      </button>
                      {r.award.tier ? (
                        <span className="px-2 py-0.5 rounded bg-[var(--pv-award-bg)] border border-[var(--pv-award-border)] text-[var(--pv-award-fg)] text-xs font-semibold inline-flex items-center gap-1">
                          <IconAward />
                          {[r.award.event || r.award.shortEvent, r.award.tier].filter(Boolean).join(" · ")}
                        </span>
                      ) : null}
                      <span className="px-2 py-0.5 rounded bg-[var(--pv-surface-subtle)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] text-xs mono">
                        {r.region === "cn" ? "中国赛区" : "国际赛区"}
                      </span>
                    </div>
                    <div className="text-xs text-[var(--pv-text-muted)] mt-0.5">
                      {r.award.track || r.topic}
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={() => onToggleCompare(r.id)}
                    className={`px-2.5 py-1 rounded-md border text-xs font-semibold shrink-0 inline-flex items-center gap-1 transition-colors ${
                      inCompare
                        ? "bg-[var(--pv-primary-soft)] border-[var(--pv-primary)] text-[var(--pv-primary-soft-fg)]"
                        : "bg-[var(--pv-bg-elevated)] border-[var(--pv-border)] text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
                    }`}
                  >
                    {inCompare ? <IconCheck /> : null}
                    {inCompare ? "已入对比" : "加入对比"}
                  </button>
                </div>

                <ProjectEvidenceDates {...r} />
                <p className="text-sm text-[var(--pv-text-secondary)] leading-relaxed">{r.summary}</p>

                {/* Quantitative Metrics with Footnote Anchors */}
                <div className="flex flex-wrap gap-2 pt-0.5">
                  {r.metrics.map((m, idx) => (
                    <button
                      key={`${m.label}-${idx}`}
                      type="button"
                      onClick={() => toggleCitations(r.id)}
                      className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-bg-elevated)] hover:bg-[var(--pv-surface-subtle)] border border-[var(--pv-border)] text-xs text-left transition-colors"
                    >
                      <span className="text-[var(--pv-text-muted)]">{m.label}：</span>
                      <span className="font-bold mono text-[var(--pv-text)]">{m.value}</span>
                      <span className="mono text-[var(--pv-award-fg)] font-semibold ml-1">[出处{m.refIdx + 1}]</span>
                    </button>
                  ))}
                </div>
              </div>

              {/* Footer Telemetry & Inline Expandable Marginalia Citations */}
              <div className="pt-2.5 border-t border-[var(--pv-border)] space-y-2.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5 mono text-[var(--pv-text-secondary)] flex-wrap">
                    {r.github.url ? (
                      <>
                        <a
                          href={r.github.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 font-semibold text-[var(--pv-link)] hover:underline underline-offset-4"
                        >
                          <IconGithub />
                          {r.github.repo}
                          <IconExternal />
                        </a>
                        <span className="inline-flex items-center gap-1">
                          <IconStar />
                          {r.github.stars.toLocaleString()}
                        </span>
                      </>
                    ) : (
                      null
                    )}
                    <ProjectVitality value={r.vitality} />
                  </div>

                  <div className="flex flex-wrap items-center gap-3">
                    {onOpenDiligence && (
                      <button type="button" onClick={() => onOpenDiligence(r)}
                        className="font-semibold text-[var(--pv-link)] hover:underline underline-offset-4">项目尽调与跟进</button>
                    )}
                    {r.section === "awards" && onOpenResearch && (
                      <button
                        type="button"
                        onClick={() => onOpenResearch(r)}
                        className="font-semibold text-[var(--pv-link)] hover:underline underline-offset-4"
                      >
                        投研证据
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => onSelectToLedger(r.id)}
                      className="text-[var(--pv-text-muted)] hover:text-[var(--pv-text)] font-medium"
                    >
                      对账详情
                    </button>
                    <button
                      type="button"
                      onClick={() => toggleCitations(r.id)}
                      className="font-semibold text-[var(--pv-link)] hover:underline underline-offset-4 inline-flex items-center gap-1"
                    >
                      <IconShield />
                      {fnOpen ? "收起原文铁证" : `展开 ${r.sources.length} 条原文铁证`}
                    </button>
                  </div>
                </div>

                {fnOpen ? (
                  <div className="p-3 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-2.5">
                    {r.sources.map((s, idx) => (
                      <div key={`${s.url}-${idx}`} className="space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-[var(--pv-text)]">
                            [出处 {idx + 1}] {s.title}
                          </span>
                          <a
                            href={s.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 text-[var(--pv-link)] font-semibold hover:underline underline-offset-4 mono shrink-0"
                          >
                            {s.domain}
                            <IconExternal />
                          </a>
                        </div>
                        <p className="text-[var(--pv-text-secondary)] leading-relaxed">{s.quote}</p>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
};
