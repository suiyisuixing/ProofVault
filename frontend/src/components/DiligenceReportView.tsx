import { useId, useState } from "react";
import { anchorLabel, licenseLabels, publicResearchLink, researchStatusLabels, vitalityLabel } from "../researchReading";
import { saveResearchSnapshot } from "../services/apiClient";
import type { ResearchSignals, ResearchVitality } from "../types/research";
import type { DiligenceEvidence, DiligenceReport } from "../types/workspace";
import { categoryLabels, compareValue } from "../workspaceReading";
import { ProjectEvidenceDates, ProjectVitality } from "./ProjectEvidenceDates";

export const workspaceField = "rounded-lg border border-[var(--pv-border)] bg-[var(--pv-surface)] px-3 py-2 text-sm text-[var(--pv-text)] focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)]";
export const workspaceButton = "rounded-lg border border-[var(--pv-border)] bg-[var(--pv-surface)] px-3 py-2 text-sm font-semibold text-[var(--pv-link)] hover:bg-[var(--pv-surface-subtle)] focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)] disabled:opacity-50";
export const workspacePrimary = "rounded-lg bg-[var(--pv-primary)] px-4 py-2 text-sm font-semibold text-[var(--pv-primary-fg)] hover:bg-[var(--pv-primary-hover)] focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)] disabled:opacity-50";
const linkClass = "font-semibold text-[var(--pv-link)] underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)]";
const titleClass = "mb-3 text-base font-bold text-[var(--pv-text)]";
const awardStates = {
  confirmed: { label: researchStatusLabels.confirmed, tone: "text-[var(--pv-verified-fg)]" },
  provisional: { label: researchStatusLabels.provisional, tone: "text-[var(--pv-award-fg)]" },
  unverified: { label: "获奖待核验", tone: "text-[var(--pv-text-secondary)]" }
};
const dateFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });
const countFormat = new Intl.NumberFormat("zh-CN");
const deltaFormat = new Intl.NumberFormat("zh-CN", { signDisplay: "exceptZero" });

export function WorkspaceTime({ value }: { value?: string }) {
  const instant = value ? new Date(value) : null;
  return instant && !Number.isNaN(instant.getTime())
    ? <time dateTime={value} className="tabular-nums">{dateFormat.format(instant)}</time>
    : <span>—</span>;
}

export function WorkspaceLink({ value, children }: { value?: string; children: React.ReactNode }) {
  const publicUrl = value ? publicResearchLink(value) : undefined;
  const mail = value && /^(?:mailto:)?[^\s@<>/?#]+@[^\s@<>/?#]+\.[^\s@<>/?#]+$/i.test(value)
    ? (/^mailto:/i.test(value) ? value : "mailto:" + value) : undefined;
  if (!publicUrl && !mail) return <span>{children}</span>;
  return <a href={publicUrl ?? mail} target="_blank" rel="noopener noreferrer" className={linkClass}>{children}</a>;
}

export function SnapshotDownload({ sha256, label, mimeType = "", kind = "raw" }: {
  sha256?: string; label: string; mimeType?: string; kind?: string;
}) {
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState("");
  if (!sha256 || !/^[0-9a-f]{64}$/i.test(sha256)) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <button type="button" className={linkClass + " text-xs disabled:opacity-50"} disabled={downloading} onClick={async () => {
        setDownloading(true);
        setError("");
        try {
          await saveResearchSnapshot({ sha256, mimeType, kind });
        } catch (failure) {
          setError(failure instanceof Error ? failure.message : "快照读取失败。");
        } finally {
          setDownloading(false);
        }
      }}>{downloading ? "正在读取…" : label}</button>
      {error && <span role="alert" className="text-xs text-[var(--pv-stale-fg)]">{error}</span>}
    </span>
  );
}

function SourceReferences({ references, evidence, proofPrefix }: {
  references: string[]; evidence: DiligenceEvidence[]; proofPrefix: string;
}) {
  const unique = Array.from(new Set(references));
  return (
    <span className="inline-flex flex-wrap gap-x-3 gap-y-1">
      {unique.map(hash => {
        const index = evidence.findIndex(proof => proof.sha256 === hash);
        if (index < 0) return <SnapshotDownload key={hash} sha256={hash} label="保存对应快照" />;
        const proofId = proofPrefix + index;
        return <button key={hash} type="button" className={linkClass + " text-xs"} onClick={() => {
          const proof = document.getElementById(proofId);
          proof?.scrollIntoView({ block: "center" });
          proof?.focus({ preventScroll: true });
        }}>证据 {index + 1}</button>;
      })}
    </span>
  );
}

function AwardSignalSummary({ signals, repository, vitality }: {
  signals: ResearchSignals; repository?: string; vitality?: ResearchVitality;
}) {
  const heading = useId();
  const safeRepository = repository ? publicResearchLink(repository) : undefined;
  const deltas = [
    signals.delta24h !== null && "24 小时 " + deltaFormat.format(signals.delta24h),
    signals.delta7d !== null && "7 天 " + deltaFormat.format(signals.delta7d)
  ].filter(Boolean).join(" · ");
  const valueClass = "font-semibold tabular-nums text-[var(--pv-text)]";
  const noteClass = "text-xs text-[var(--pv-text-secondary)]";
  return (
    <section aria-labelledby={heading}>
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <h4 id={heading} className="text-base font-bold text-[var(--pv-text)]">本地投研观测</h4>
        {safeRepository && <span className="text-sm"><WorkspaceLink value={safeRepository}>已观测代码仓</WorkspaceLink></span>}
      </div>
      <dl className="grid gap-x-5 gap-y-3 border-y border-[var(--pv-border)] py-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <div className="space-y-1">
          <dt className={noteClass}>星标观测</dt>
          <dd className={valueClass}>{signals.stars === null ? "待核验" : countFormat.format(signals.stars)}</dd>
          {signals.observation === "baseline" && <dd className={noteClass}>首次观测基线（待后续复测增量）</dd>}
          {signals.observation === "history" && deltas && <dd className={noteClass + " tabular-nums"}>{deltas}</dd>}
          {signals.observedAt && <dd className={noteClass}><WorkspaceTime value={signals.observedAt} /></dd>}
        </div>
        <div className="space-y-1">
          <dt className={noteClass}>项目活跃度</dt>
          <dd className={valueClass}>{vitalityLabel(vitality ?? signals.vitality)}</dd>
          {signals.latestCommitAt && <dd className={noteClass}>最近提交 <WorkspaceTime value={signals.latestCommitAt} /></dd>}
          {signals.commitCount30d !== null && <dd className={noteClass + " tabular-nums"}>近 30 天观测到 {countFormat.format(signals.commitCount30d)} 次提交</dd>}
        </div>
        <div className="space-y-1">
          <dt className={noteClass}>商用许可尽调</dt>
          <dd className={valueClass}>{licenseLabels[signals.licenseReview]}</dd>
          {signals.license && <dd className={noteClass + " break-words"}>{signals.license}</dd>}
        </div>
        <div className="space-y-1">
          <dt className={noteClass}>多源证据</dt>
          <dd className={valueClass}>{signals.evidenceCount}／4 类证据</dd>
        </div>
      </dl>
    </section>
  );
}

export function DiligenceReportView({ report }: { report: DiligenceReport }) {
  const proofPrefix = useId() + "-proof-";
  const status = report.awardStatus ? awardStates[report.awardStatus] : undefined;
  const awardTier = report.awardStatus === "confirmed" || report.awardStatus === "provisional" ? report.awardTier : undefined;
  const category = report.researchCategory === "unreviewed" ? "待分类"
    : report.researchCategory ? categoryLabels[report.researchCategory] : undefined;
  const investorSignals = report.kind === "award" ? report.investorSignals : undefined;
  const release = report.facts.latestRelease && (report.facts.latestReleaseKind === "prerelease"
    ? report.facts.latestRelease + " · 预发布" : report.facts.latestRelease);
  const facts = [
    ["参赛单位", report.awardInstitution], ["投研分类", category],
    ["公众号", report.kind === "article" ? report.publisher : undefined],
    ["工程形态", status || report.kind === "article" ? undefined : report.shape], ["最近发布", release],
    ...(investorSignals ? [] : [
      ["Stars", report.facts.stars], ["近 30 日提交", report.facts.commits30d], ["开源许可", report.facts.license]
    ])
  ].filter(([, value]) => value !== null && value !== undefined && value !== "");
  return (
    <div className="space-y-6">
      <header className="space-y-2">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
          <h3 className="min-w-0 break-words text-xl font-bold"><WorkspaceLink value={report.url}>{report.title}</WorkspaceLink></h3>
          <p className="text-xs text-[var(--pv-text-secondary)]">本次快照 <WorkspaceTime value={report.capturedAt} /></p>
        </div>
        {report.kind === "article" && <p className="text-sm text-[var(--pv-text-secondary)]">公众号文章</p>}
        {(report.awardEvent || awardTier) && <p className="text-sm font-semibold text-[var(--pv-award-fg)]">
          {[report.awardEvent, awardTier].filter(Boolean).join(" · ")}
        </p>}
        <ProjectEvidenceDates awardDate={report.awardDate} eventDate={report.eventDate}
          firstCapturedAt={report.firstCapturedAt} latestActivityAt={report.latestActivityAt} />
        {report.kind === "award" && !investorSignals && <ProjectVitality value={report.vitality} />}
        {report.description && <p className="max-w-[72ch] whitespace-pre-wrap break-words text-sm leading-6 text-[var(--pv-text-secondary)]">{report.description}</p>}
        <dl className="grid gap-x-5 gap-y-2 border-y border-[var(--pv-border)] py-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
          {status && <div className="space-y-1">
            <dt className="text-xs text-[var(--pv-text-secondary)]">获奖状态</dt>
            <dd className={"font-semibold " + status.tone}>{status.label}</dd>
          </div>}
          {facts.map(([label, value]) => (
            <div key={String(label)} className="space-y-1"><dt className="text-xs text-[var(--pv-text-secondary)]">{label}</dt><dd className="break-words font-semibold tabular-nums">{compareValue(value)}</dd></div>
          ))}
          {!investorSignals && report.facts.latestCommitAt && <div className="space-y-1"><dt className="text-xs text-[var(--pv-text-secondary)]">最近提交</dt><dd className="font-semibold"><WorkspaceTime value={report.facts.latestCommitAt} /></dd></div>}
          {!investorSignals && report.facts.licenseReview && <div className="space-y-1"><dt className="text-xs text-[var(--pv-text-secondary)]">许可尽调</dt><dd className="font-semibold">{licenseLabels[report.facts.licenseReview] || report.facts.licenseReview}</dd></div>}
        </dl>
      </header>

      {investorSignals && <AwardSignalSummary signals={investorSignals} repository={report.observedRepository} vitality={report.vitality} />}

      {report.signals.length > 0 && (
        <section>
          <h4 className={titleClass}>技术判断与依据</h4>
          <dl className="divide-y divide-[var(--pv-border)] border-y border-[var(--pv-border)]">
            {report.signals.map((signal, index) => (
              <div key={index} className="grid gap-2 py-3 text-sm sm:grid-cols-[minmax(0,1fr)_minmax(0,3fr)]">
                <dt className="font-semibold">{signal.label}</dt>
                <dd className="min-w-0 space-y-1 break-words text-[var(--pv-text-secondary)]">
                  <p className="font-semibold text-[var(--pv-text)]">{compareValue(signal.value)}</p>
                  {signal.detail && <p>{signal.detail}</p>}
                  <SourceReferences references={signal.evidence} evidence={report.evidence} proofPrefix={proofPrefix} />
                </dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      <section>
        <h4 className={titleClass}>团队与公开来源</h4>
        {report.team.length ? <ul className="divide-y divide-[var(--pv-border)] border-y border-[var(--pv-border)]">
          {report.team.map((person, index) => (
            <li key={index} className="space-y-2 py-3 text-sm">
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 break-words">
                <span className="font-semibold"><WorkspaceLink value={person.profileUrl}>{person.name}</WorkspaceLink></span>
                <span className="text-xs text-[var(--pv-text-secondary)]">{[person.role, person.affiliation].filter(Boolean).join(" · ")}</span>
                <SourceReferences references={[person.evidenceSha256].filter(Boolean)} evidence={report.evidence} proofPrefix={proofPrefix} />
              </div>
              {person.publicLinks.length > 0 && <div className="space-y-1"><h5 className="text-xs text-[var(--pv-text-secondary)]">原文公开的联络渠道</h5>
                <ul className="flex flex-wrap gap-x-4 gap-y-1">
                  {person.publicLinks.map((link, index) => <li key={index} className="flex flex-wrap items-baseline gap-1.5 break-all"><WorkspaceLink value={link.url}>{link.label}</WorkspaceLink><SourceReferences references={[link.evidenceSha256].filter(Boolean)} evidence={report.evidence} proofPrefix={proofPrefix} /></li>)}
                </ul>
              </div>}
              {person.representativeRepositories.length > 0 && <div className="space-y-1"><h5 className="text-xs text-[var(--pv-text-secondary)]">其他公开仓库</h5>
                <ul className="flex flex-wrap gap-x-4 gap-y-1">
                  {person.representativeRepositories.map((link, index) => <li key={index} className="flex flex-wrap items-baseline gap-1.5 break-all"><WorkspaceLink value={link.url}>{link.label}</WorkspaceLink><SourceReferences references={[link.evidenceSha256].filter(Boolean)} evidence={report.evidence} proofPrefix={proofPrefix} /></li>)}
                </ul>
              </div>}
            </li>
          ))}
        </ul> : <p className="text-sm text-[var(--pv-text-secondary)]">暂无可引用的团队公开资料。</p>}
      </section>

      {report.related.length > 0 && <section>
        <h4 className={titleClass}>代码、论文、赛事和演示</h4>
        <ul className="divide-y divide-[var(--pv-border)] border-y border-[var(--pv-border)]">
          {report.related.map((related, index) => (
            <li key={index} className="space-y-1 py-3 text-sm">
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 break-words">
                <WorkspaceLink value={related.url}>{related.title}</WorkspaceLink>
                <span className={related.status === "verified" ? "text-xs text-[var(--pv-verified-fg)]" : "text-xs text-[var(--pv-text-secondary)]"}>{related.status === "verified" ? "已核验关联" : "候选待核实关联"}</span>
              </div>
              <p className="break-words text-[var(--pv-text-secondary)]">{related.reason}</p>
              <SourceReferences references={[related.evidenceSha256].filter(Boolean)} evidence={report.evidence} proofPrefix={proofPrefix} />
            </li>
          ))}
        </ul>
      </section>}

      {report.questions.length > 0 && <section>
        <h4 className={titleClass}>待核实问题</h4>
        <ul className="list-disc space-y-2 ps-5 text-sm leading-5 text-[var(--pv-text-secondary)]">
          {report.questions.map((question, index) => <li key={index}>{question}</li>)}
        </ul>
      </section>}

      <section aria-label="尽调原文证据">
        <h4 className={titleClass}>原文与本地快照</h4>
        <ol className="divide-y divide-[var(--pv-border)] border-y border-[var(--pv-border)]">
          {report.evidence.map((proof, index) => (
            <li key={index} id={proofPrefix + index} tabIndex={-1} className="space-y-1.5 py-3 focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)]">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 text-sm">
                <p className="min-w-0 break-words"><WorkspaceLink value={proof.url}>{index + 1}. {proof.label}</WorkspaceLink>{proof.anchor && <span className="ml-2 text-xs text-[var(--pv-text-secondary)]">{anchorLabel(proof.anchor)}</span>}</p>
                <SnapshotDownload sha256={proof.sha256} label="保存本地快照" mimeType={proof.mimeType} kind={proof.kind} />
              </div>
              <p className="break-all font-mono text-xs text-[var(--pv-text-secondary)]">SHA-256 {proof.sha256}</p>
              <p className="text-xs text-[var(--pv-text-secondary)]">HTTP {proof.httpStatus} · <WorkspaceTime value={proof.fetchedAt} /></p>
              {proof.quote && <p className="max-w-[72ch] break-words text-sm leading-5 text-[var(--pv-text-secondary)]">{proof.quote}</p>}
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}
