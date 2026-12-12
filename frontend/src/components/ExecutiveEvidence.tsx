import type { IntelligenceRecord, MetricItem, RepositoryCandidate } from "../types/intelligence";
import type { LicenseReview } from "../types/research";
import { publicResearchLink } from "../researchReading";
import type { AuditClaim, AuditDrawerRequest, AuditEvidence } from "./AuditEvidenceDrawer";
import { IconShield } from "./Icons";
import { businessDate } from "./ProjectEvidenceDates";
export { ProjectVitality as VitalityBadge } from "./ProjectEvidenceDates";

export function businessLink(value?: string): string | undefined {
  const link = value && publicResearchLink(value);
  if (!link) return undefined;
  const url = new URL(link);
  if (url.hostname.startsWith("api.") || url.hostname === "raw.githubusercontent.com" ||
      /^\/api(?:\/|$)/i.test(url.pathname)) return undefined;
  return link;
}

export function businessText(value?: string): string {
  return (value || "")
    .replace(/\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})\b/g, businessDate)
    .replace(/(?:https?:\/\/)?(?:api\.[a-z0-9.-]+|raw\.githubusercontent\.com)(?:\/[^\s<>）)\]，。；、！？]*)?/gi, "来源接口")
    .replace(/https?:\/\/[^\s/]+\/api\/[^\s<>）)\]，。；、！？]*/gi, "来源接口")
    .replace(/\bHTTP\s+[1-5]\d{2}(?:\s+OK)?\b/gi, "采集凭证")
    .replace(/\b(?:SHA-256\s*[：:=]?\s*)?[0-9a-f]{64}\b/gi, "本地快照");
}

export function evidenceCount(evidence: readonly AuditEvidence[]): number {
  return new Set(evidence.flatMap(item => item.sha256 && /^[a-f0-9]{64}$/i.test(item.sha256)
    ? [item.sha256] : item.allowLatest ? [item.url] : [])).size;
}

export function EvidenceBadge({ count, onClick, className = "" }: {
  count: number; onClick: () => void; className?: string;
}) {
  return <button type="button" aria-haspopup="dialog" onClick={onClick}
    className={`executive-chip inline-flex items-center gap-1.5 hover:underline ${className}`}>
    <IconShield className="h-3.5 w-3.5" />
    {count ? `证据 · ${count} 份本地快照` : "核对证据"}
  </button>;
}

export function LicenseBadge({ license, review }: { license?: string; review?: LicenseReview }) {
  const name = license?.trim();
  const compatible = review === "permissive" || !!name && /^(?:MIT|Apache-2\.0|BSD-[23]-Clause|ISC|0BSD)$/i.test(name);
  const reciprocal = review === "copyleft" || !!name && /^(?:A?GPL|LGPL|MPL)[-\s]/i.test(name);
  if (compatible) return <span className="executive-chip is-positive">{name ? `${name} · 商用友好` : "宽松许可"}</span>;
  if (reciprocal) return <span className="executive-chip is-review">{name || "互惠许可"} · 核对开源义务</span>;
  return <span className={`executive-chip ${name ? "is-review" : ""}`}>
    {name ? `${name} · 条款待核验` : "协议未声明"}
  </span>;
}

export function metricLabel(metric: MetricItem): string {
  const condition = metric.evidence?.condition;
  return condition ? `${metric.label} · ${condition}` : metric.label;
}

type ArchiveClaims = Pick<IntelligenceRecord, "metrics" | "unverifiedMetrics">;

export function legacyMetricCount(record: ArchiveClaims): number {
  return (record.unverifiedMetrics?.length ?? 0) +
    record.metrics.filter(metric => metric.evidence?.status !== "matched").length;
}

export const repositoryRoleLabels: Record<RepositoryCandidate["role"], string> = {
  project: "项目仓库", dependency: "第三方依赖", reference: "引用仓库", comparison: "对照实现", unknown: "待确认用途",
};
const repositoryVerdicts = {
  matched: "match", insufficient: "insufficient", not_checked: "unchecked", fetch_failed: "failed",
} as const;

export function archiveAudit(record: ArchiveClaims & Pick<IntelligenceRecord, "name" | "sources" | "repositoryCandidates">): AuditDrawerRequest {
  const evidence = record.sources.map((source): AuditEvidence => ({
    url: source.url, label: source.title || "原始来源", kind: "公开来源", fetchedAt: source.fetchedAt,
    httpStatus: source.httpCode, quote: source.quote, sha256: source.rawSha256, anchor: source.anchor,
    allowLatest: Boolean(source.snapshotPath)
  }));
  return {
    title: record.name,
    evidence,
    claims: [...record.metrics, ...(record.unverifiedMetrics ?? [])].map<AuditClaim>((metric, index) => {
      const source = record.sources[metric.refIdx];
      return {
        id: String(index), label: metricLabel(metric), value: metric.value, evidence: source ? [source.rawSha256 || source.url] : [],
        verdict: metric.evidence?.status === "matched" ? "match" :
          metric.evidence?.status === "insufficient_evidence" ? "insufficient" : undefined,
        detail: metric.evidence?.reason, quote: metric.evidence?.quote, anchor: metric.evidence?.anchor,
        origin: metric.evidence?.origin, decidedAt: metric.evidence?.checkedAt
      };
    }).concat((record.repositoryCandidates ?? []).map((candidate, index) => ({
      id: "repository-" + index, label: repositoryRoleLabels[candidate.role], value: candidate.url,
      verdict: repositoryVerdicts[candidate.status], detail: candidate.reason,
      evidence: evidence.filter(source => source.url === candidate.sourceUrl || candidate.evidenceUrls?.includes(source.url)).map(source => source.sha256 || source.url),
      origin: candidate.origin ?? "public_source", quote: candidate.quote, anchor: candidate.anchor, decidedAt: candidate.checkedAt,
    })))
  };
}
