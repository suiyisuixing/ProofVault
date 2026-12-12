import { useState, type ReactNode } from "react";
import { publicResearchLink } from "../researchReading";
import { saveResearchSnapshot } from "../services/apiClient";
import type { DiligenceReport } from "../types/workspace";
import { AuditEvidenceDrawer, auditDecision, claimLabels, type AuditClaim, type AuditDrawerRequest } from "./AuditEvidenceDrawer";
import { businessLink, businessText, EvidenceBadge, evidenceCount, LicenseBadge, VitalityBadge } from "./ExecutiveEvidence";
import { ArticleEvidenceDates, BusinessDate, ProjectEvidenceDates } from "./ProjectEvidenceDates";

export const workspaceField = "executive-input";
export const workspaceButton = "executive-button";
export const workspacePrimary = "executive-button is-primary";
const linkClass = "font-semibold text-[var(--pv-link)] underline-offset-4 hover:underline";
const numberFormat = new Intl.NumberFormat("zh-CN");
const signedNumber = new Intl.NumberFormat("zh-CN", { signDisplay: "exceptZero" });

export function WorkspaceTime({ value }: { value?: string }) {
  return <BusinessDate value={value} />;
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

const directLinkLabels = { repository: "开源代码仓", award: "赛事获奖公告", paper: "论文原文", demo: "演示视频", article: "文章原文" };

function decisionLinks(report: DiligenceReport) {
  const candidates = [
    { kind: report.kind, url: report.url },
    ...report.related.filter(link => report.claims?.some(claim =>
      claim.verdict === "match" && claim.value === link.url))
  ];
  const kindSeen = new Set<string>();
  return candidates.flatMap(({ kind, url }) => {
    const href = businessLink(url);
    if (!href || kindSeen.has(kind)) return [];
    kindSeen.add(kind);
    return [{ href, label: directLinkLabels[kind] }];
  }).slice(0, 3);
}

const shapeLabels: Record<string, string> = {
  "底层引擎/系统工程": "系统／底层工程",
  "含评测与数据管线应用": "含评测与数据管线",
  "早期原型/薄封装 Demo": "早期薄封装原型",
  "纯文档/资料列表": "纯文档／资料集"
};

export function DiligenceReportView({ report, tracking }: { report: DiligenceReport; tracking?: ReactNode }) {
  const [audit, setAudit] = useState<AuditDrawerRequest | null>(null);
  const description = report.description?.trim() || "";
  const prefix = description.startsWith(report.title) && description.slice(report.title.length).match(/^(?:\s*[:：–—]\s*|\s+-\s+|$)/);
  const summary = prefix ? description.slice(report.title.length + prefix[0].length) : description;
  const isProject = report.kind === "repository" || report.kind === "award";
  const facts = report.facts;
  const investor = report.investorSignals;
  const vitality = report.vitality ?? investor?.vitality;
  const awardClaim = report.claims?.find(claim => claim.kind === "award");
  const snapshotCount = evidenceCount(report.evidence);
  const stars = facts.stars ?? investor?.stars;
  const commits = facts.commits30d ?? investor?.commitCount30d;
  const weeks = facts.activeWeeks90d ?? investor?.activeWeeks90d;
  const latestCommit = facts.latestCommitAt || investor?.latestCommitAt;
  const latestRelease = facts.latestReleaseAt || investor?.latestReleaseAt;
  const activityLimits = facts.activityLimits ?? investor?.activityLimits ?? [];
  const award = [report.awardEvent, report.awardStatus !== "unverified" ? report.awardTier : undefined].filter(Boolean).join(" · ");
  const team = [...new Set([report.awardInstitution, ...report.team.map(person => [person.name, person.affiliation].filter(Boolean).join(" · "))]
    .filter((person): person is string => Boolean(person)))].slice(0, 4);
  const stack = report.signals.find(signal => signal.label === "技术栈构成") ??
    report.signals.find(signal => signal.label === "主要编程语言" || signal.label === "模型 SDK 清单");
  const engineering = shapeLabels[report.shape] || (report.kind === "repository" && report.shape ? report.shape : "工程形态待核验");

  const metrics = isProject ? [
    { id: "stars", label: "公开星标", value: stars,
      note: typeof investor?.delta7d === "number" ? "近 7 日 " + signedNumber.format(investor.delta7d)
        : typeof investor?.delta24h === "number" ? "近 24 小时 " + signedNumber.format(investor.delta24h)
        : investor?.observation === "baseline" ? "首次观测基线（待后续复测增量）" : "按公开时点观测" },
    { id: "commits", label: "近 30 天提交", value: commits, note: commits == null ? "覆盖不足" : "默认分支" },
    { id: "weeks", label: "近 90 天有提交的周数", value: weeks, note: weeks == null ? "覆盖不足" : "按连续 7 天分组" },
  ] : [];
  const decisions = report.claims ?? [];
  const claims: AuditClaim[] = [
    ...decisions.map((claim, index) => auditDecision(claim.kind || "decision-" + index, claim, claim.label || claim.kind || "声明")),
    ...report.signals.map((signal, index) => ({ ...signal, id: "signal-" + index, origin: "public_source" as const })),
    ...metrics.filter(metric => !decisions.some(claim => claim.kind === metric.id)).map(metric => ({
      id: metric.id, label: metric.label, value: metric.value ?? null, detail: metric.note,
    })),
    ...report.team.map((person, index) => ({
      id: "person-" + index, label: "团队公开资料", value: person.name,
      detail: [person.role, person.affiliation, person.profileUrl, ...person.publicLinks.map(link => link.label + " " + link.url),
        ...person.representativeRepositories.map(link => link.label + " " + link.url)].filter(Boolean).join("\n"),
      evidence: [person.evidenceSha256], origin: "public_source" as const,
    })),
    ...report.questions.map((question, index) => ({
      id: "question-" + index, label: "待核实问题", value: question, verdict: "unchecked" as const
    }))
  ];

  function showAudit(focusClaim?: string) {
    setAudit({ title: report.title, evidence: report.evidence, claims, focusClaim, initialTab: focusClaim ? "claims" : "sources" });
  }

  return (
    <article className="executive-card decision-card" aria-label={report.title}>
      <div className="decision-topline">
        <div>
          <div className="executive-eyebrow">{report.kind === "award" ? "竞赛作品" : report.kind === "repository" ? "公开代码项目" : report.kind === "paper" ? "研究论文" : "公开情报"}</div>
          <h3>{businessText(report.title)}</h3>
          {award && <p className="decision-award">{businessText(award)}</p>}
        </div>
        <div className="decision-actions">
          {tracking}
          <EvidenceBadge count={snapshotCount} onClick={() => showAudit(report.kind === "award" ? "award" : undefined)} />
        </div>
      </div>

      {isProject && <div className="decision-badges" aria-label="决策判断">
        {report.kind === "award" && <VitalityBadge value={decisions.length ? vitality : undefined} />}
        {report.kind === "award" && <span className="executive-chip"
          data-tone={awardClaim?.verdict === "match" ? "positive" : "review"}>
          {report.awardStatus === "provisional" ? "拟授奖公示" : awardClaim?.verdict === "match"
            ? "正式获奖 · 匹配" : "获奖 · " + (awardClaim ? claimLabels[awardClaim.verdict] : "旧版待复核")}
        </span>}
        {report.kind === "award" && <span className="executive-chip">仓库归属 · {
          decisions.some(claim => claim.kind?.startsWith("repository") && claim.verdict === "match") ? "匹配" : "待复核"
        }</span>}
        <span className="executive-chip" data-tone={shapeLabels[report.shape] ? "info" : "neutral"}>{engineering}</span>
        <LicenseBadge license={investor?.license || facts.license} review={investor?.licenseReview || facts.licenseReview} />
      </div>}

      <div className="decision-summary">
        <section aria-label="项目摘要">
          {summary && <p>{businessText(summary)}</p>}
          {report.publisher && <p className="decision-context"><span>来源</span> {businessText(report.publisher)}</p>}
          {(team.length > 0 || report.kind === "award" || report.kind === "repository") &&
            <p className="decision-context"><span>团队归属</span> {team.length ? team.map(businessText).join(" / ") : "待核验"}</p>}
          {(stack?.value || report.kind === "repository" || report.kind === "award") && <p className="decision-context"><span>技术栈</span> {stack?.value ? <button type="button" className={linkClass} aria-haspopup="dialog"
            onClick={() => showAudit("signal-" + report.signals.indexOf(stack))}>{businessText(String(stack.value))}</button>
            : "待获取源码构成"}</p>}
        </section>
        {decisionLinks(report).length > 0 && <nav aria-label="项目直达" className="decision-links">
          {decisionLinks(report).map(link => <a key={link.href} href={link.href} target="_blank" rel="noopener noreferrer">{link.label} ↗</a>)}
        </nav>}
      </div>

      {isProject && <div className="decision-metrics" aria-label="关键观测">
        {metrics.map(metric => (
          <button type="button" key={metric.id} onClick={() => showAudit(metric.id)} aria-haspopup="dialog">
            <span>{metric.label}</span>
            <strong>{typeof metric.value === "number" ? numberFormat.format(metric.value) : metric.value ?? "—"}</strong>
            <small>{metric.note}</small>
          </button>
        ))}
      </div>}
      {isProject && <div className="space-y-1 text-xs text-[var(--pv-text-secondary)]">
        <p>最近提交 <WorkspaceTime value={latestCommit} /> · 最近发版 <WorkspaceTime value={latestRelease} /></p>
        {activityLimits.length > 0 && <p>{activityLimits.join(" · ")}</p>}
      </div>}
      <div className="decision-footer">
        {report.kind === "article" ?
          <ArticleEvidenceDates publishedAt={report.eventDate} capturedAt={report.firstCapturedAt || report.capturedAt} /> :
          <ProjectEvidenceDates awardDate={report.awardDate} eventDate={report.eventDate}
            firstCapturedAt={report.firstCapturedAt || report.capturedAt} latestActivityAt={report.latestActivityAt || latestCommit} />}
        {report.questions.length > 0 && <button className={linkClass + " text-xs"} type="button"
          onClick={() => showAudit("question-0")}>待核实 {report.questions.length} 项</button>}
      </div>
      <AuditEvidenceDrawer request={audit} onClose={() => setAudit(null)} />
    </article>
  );
}
