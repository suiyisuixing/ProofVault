import re

from app.analytics.award_claims import AwardFinding, AwardScope, different_rank, exact_key
from app.analytics.claim_models import ClaimDecision, ClaimInput
from app.analytics.diligence_models import DiligenceReport
from app.provenance_gate import repo_identity, sha256_text
from app.research.enrichment import canonical_url
from app.workspace.batch_models import BatchRow


def row_decision(row: BatchRow, stamp: str, **fields) -> ClaimDecision:
    return ClaimDecision(kind="input-award", label="输入奖项", value=row.award, decided_at=stamp,
                         input=ClaimInput(quote=row.original_text or row.award, anchor=row.anchor), **fields)


def row_scope(row: BatchRow) -> AwardScope:
    return AwardScope(row.event, row.edition, row.year, row.track)


def finding_evidence(report: DiligenceReport, finding: AwardFinding):
    return [source for source in report.evidence if source.sha256 in finding.evidence and source.quote
            and (not finding.anchor or source.anchor == finding.anchor)]


def has_identity(row: BatchRow, finding: AwardFinding) -> bool:
    members = {exact_key(name) for name in finding.people}
    institution = exact_key(row.institution)
    if institution and institution not in members | {exact_key(finding.institution)}:
        return False
    if row.team:
        expected = {exact_key(name) for name in re.split(r"[、，,；;/]+", row.team) if exact_key(name)}
        if not expected or not expected <= members:
            return False
    return bool(institution or row.team or row.project_url or row.award_source)


def evaluate_award(row: BatchRow, report: DiligenceReport, stamp: str) -> ClaimDecision:
    def decision(verdict, reason, evidence=()):
        return row_decision(row, stamp, verdict=verdict, reason=reason, evidence=list(evidence))

    if not row.tier:
        return decision("unchecked", "原名单未声明奖级")
    if not row.event:
        return decision("insufficient", "原名单缺少赛事，无法对比同一赛事的奖级")
    scope = row_scope(row)
    scoped = [finding for finding in report.award_findings if scope.matches(finding.scope)]
    if not scoped:
        return decision("insufficient", "未找到与输入赛事、届次、年份及赛道一致的官方记录")
    identified = [finding for finding in scoped if has_identity(row, finding)]
    if not identified:
        return decision("insufficient", "同赛事记录尚不能匹配输入的机构或团队身份")
    exact = [finding for finding in identified if exact_key(finding.tier) == exact_key(row.tier)]
    final = [proof for finding in exact if finding.state == "final" for proof in finding_evidence(report, finding)]
    if final:
        return decision("match", "同赛事的正式结果支持输入项目身份与奖级", final)
    final_findings = [finding for finding in identified if finding.state == "final"]
    if scope.explicit_division and len(final_findings) == 1:
        official = final_findings[0]
        if official.exclusive_rank and different_rank(row.tier, official.tier) and (evidence := finding_evidence(report, official)):
            return decision("conflict", "同届同赛道的正式名次与输入奖级冲突", evidence)
    if exact:
        provisional = [proof for finding in exact for proof in finding_evidence(report, finding)]
        return decision("insufficient", "奖级存在拟授奖记录或缺少可定位的正式结果", provisional)
    return decision("insufficient", "所查结果未明确支持或排除原名单奖级")


def repository_key(url: str) -> str:
    return "/".join(repo_identity(url) or ()).casefold()


def project_identity(row: BatchRow, report: DiligenceReport) -> str:
    if row.project_url and canonical_url(row.project_url) == canonical_url(report.url):
        return canonical_url(report.url)
    for finding in report.award_findings:
        if finding.state == "final" and finding.institution and finding.people and has_identity(row, finding):
            people = sorted({exact_key(person) for person in finding.people})
            identity = "|".join([exact_key(report.title), exact_key(finding.institution), *people])
            return "team-" + sha256_text(identity)[:32]
    if report.award_findings:
        return report.key
    # A name-only search key can be shared by unrelated teams.
    return "row-" + row.anchor
