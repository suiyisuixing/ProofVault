from urllib.parse import parse_qs, urlsplit

from app.analytics.award_state import award_relation, observed_timestamp, vitality_label, witnessed_day
from app.analytics.claim_models import ClaimDecision
from app.analytics.diligence_models import DiligenceReport
from app.provenance_gate import repo_identity
from app.research.models import ResearchEvidence


AFTER_AWARD = {"confirmed_post_award_active", "recent_post_award_maintenance"}


def repository_source(proof: ResearchEvidence, identity, endpoint: str = "") -> bool:
    """Match the provider and the entire repository path, not just an endpoint suffix."""
    if proof.kind != "repository" or not identity:
        return False
    parts = urlsplit(proof.url)
    if endpoint:
        if not parts.path.endswith("/" + endpoint):
            return False
        parts = parts._replace(path=parts.path.rsplit("/", 1)[0])
    return repo_identity(parts.geturl()) == identity


def activity_proofs(report: DiligenceReport, claims: list[ClaimDecision]) -> tuple[list[ResearchEvidence], str]:
    award = next((row for row in claims if row.kind == "award" and row.verdict == "match"), None)
    if not award or report.vitality not in AFTER_AWARD:
        return [], ""
    official = next((finding for finding in report.award_findings
                     if finding.state == "final" and finding.tier == report.award_tier
                     and " · ".join(filter(None, (finding.event, finding.edition, finding.track))) == report.award_event
                     and (not finding.year or finding.year == report.award_date[:4])
                     and any(proof.sha256 in finding.evidence and proof.anchor == finding.anchor
                             for proof in award.evidence)), None)
    if not official:
        return [], ""
    result = next((proof for proof in award.evidence if proof.sha256 in official.evidence
                   and proof.anchor == official.anchor and proof.quote
                   and proof.url.partition("#")[0] == report.url.partition("#")[0]), None)
    if not result:
        return [], ""
    url = result.url.partition("#")[0] + ("#" + result.anchor if result.anchor else "")
    date = next((signal for signal in report.signals if signal.label == "获奖公布日"
                 and signal.value == report.award_date and signal.url == url
                 and signal.detail == " · ".join((report.title, report.award_event, report.award_tier))), None)
    if not date or not date.evidence:
        return [], ""
    dates = [proof for proof in report.evidence if proof.sha256 in date.evidence and proof.quote
             and (proof.sha256 != result.sha256 or proof.anchor == result.anchor)]
    if (set(date.evidence) != {proof.sha256 for proof in dates}
            or not any(witnessed_day(report.award_date, proof.quote) for proof in dates)):
        return [], ""
    identity = repo_identity(report.observed_repository)
    attribution = next((proof for row in claims if row.kind.startswith("repository-") and row.verdict == "match"
                        and repo_identity(row.value) == identity for proof in row.evidence
                        if repository_source(proof, identity) or repository_source(proof, identity, "readme")), None)
    observed = observed_timestamp(report.facts.activity_observed_at)
    if not attribution or not observed:
        return [], ""
    development, details = [], []
    for endpoint, label, stamp in (("commits", "提交", report.facts.latest_commit_at),
                                   ("releases", "发版", report.facts.latest_release_at)):
        if award_relation(stamp, report.award_date, observed_at=observed) != "after":
            continue
        proof = next((proof for signal in report.signals
                      if signal.label == "已核验仓库的最近" + label and signal.value == stamp
                      for proof in report.evidence if proof.sha256 in signal.evidence
                      and repository_source(proof, identity, endpoint)
                      and observed_timestamp(proof.quote.partition(" · ")[0]) == observed_timestamp(stamp)), None)
        if proof:
            development.append(proof)
            details.append(f"{label} {stamp[:10]}")
    if report.vitality == "recent_post_award_maintenance":
        hashes = set(report.facts.recent_commit_evidence)
        window = [proof for proof in report.evidence if proof.sha256 in hashes
                  and repository_source(proof, identity, "commits")]
        if (not hashes or hashes != {proof.sha256 for proof in window}
                or not any(repository_source(proof, identity, "commits") for proof in development)
                or (report.facts.post_award_weeks_90d or 0) < 2 or not report.facts.commits_30d):
            return [], ""
        development.extend(window)
    if not development:
        return [], ""
    evidence = {(p.sha256, p.url, p.anchor): p for p in (result, *dates, attribution, *development)}
    reason = f"{date.detail}，获奖基准日 {report.award_date}。已归属仓库的赛后记录为{'、'.join(details)}"
    return list(evidence.values()), reason


def report_claims(report: DiligenceReport, *, decided_at: str) -> list[ClaimDecision]:
    """Project decisions come from a parser or an attribution rule."""
    claims: list[ClaimDecision] = []

    repo = report.url if report.kind == "repository" else report.observed_repository
    repository_identity = repo_identity(repo) if repo else None

    def add(kind, label, value, verdict, reason, hashes=(), *, anchor="", endpoint=""):
        evidence = [
            source.model_copy(update={"anchor": source.anchor or anchor})
            for source in report.evidence if source.sha256 in hashes
            and (kind != "award" or not anchor or source.anchor == anchor)
            and (not endpoint or repository_source(source, repository_identity, endpoint))
            and (kind not in {"commits", "weeks"} or report.kind != "award"
                 or "since" in parse_qs(urlsplit(source.url).query))
        ]
        # Keep an explicit prior computation as a requirement for each match.
        if verdict == "match" and not evidence:
            verdict, reason = "insufficient", "判定缺少可定位的公开来源"
        claims.append(ClaimDecision(
            kind=kind, label=label, value="" if value is None else str(value),
            verdict=verdict, reason=reason, evidence=evidence, decided_at=decided_at,
        ))

    award_signal = None
    if report.kind == "award":
        award_signal = next((signal for signal in report.signals if signal.label in {
            "正式奖项", "拟授奖项", "既有项目已核验奖项",
        }), None)
        finding = " · ".join(filter(None, (report.award_event, report.award_tier)))
        official = next((row for row in report.award_findings
                         if row.tier == report.award_tier and row.state == "final"
                         and " · ".join(filter(None, (row.event, row.edition, row.track))) == report.award_event), None)
        add("award", "公开获奖发现", finding,
            "match" if report.award_status == "confirmed" and award_signal else "insufficient",
            ("主办方正式结果支持该作品与奖项" if report.award_status == "confirmed" and award_signal
             else "拟授奖公示尚未确认正式奖项" if report.award_status == "provisional"
             else "尚未取得可确定该作品奖项的正式结果"),
            official.evidence if official else award_signal.evidence if award_signal else (),
            anchor=official.anchor if official else "")

    for index, link in enumerate(report.related):
        category = "repository" if link.kind == "repository" else "association"
        add(f"{category}-{index}", "项目仓库归属" if category == "repository" else "资料归属",
            link.url, "match" if link.status == "verified" else "insufficient",
            link.reason, (link.evidence_sha256,))
    direct = next((signal for signal in report.signals if signal.label == "公开仓库"), None)
    if report.kind == "repository":
        add("repository", "所查仓库身份", report.url, "match" if direct else "insufficient",
            "公开仓库接口确认所查仓库身份" if direct else "公开仓库的身份待确认",
            direct.evidence if direct else ())
    elif report.kind == "award" and not any(item.kind.startswith("repository-") for item in claims):
        add("repository", "项目仓库归属", None, "insufficient", "尚未发现可交叉核验的项目仓库")

    if repository_identity:
        owner_repo = "/".join(repository_identity[1:]).casefold()
        star_signal = next((signal for signal in report.signals if signal.label == "星标观察值"), None)
        meta = tuple(
            source.sha256 for source in report.evidence
            if f"/repos/{owner_repo}" in source.url.casefold().rstrip("/")
            and source.url.casefold().rstrip("/").endswith(f"/repos/{owner_repo}")
        )
        add("stars", "公开星标", report.facts.stars,
            "match" if report.facts.stars is not None else "insufficient",
            "所查仓库公开星标字段的时点观测" if report.facts.stars is not None else "本次未取得仓库星标",
            star_signal.evidence if star_signal else meta,
            anchor="JSON /stargazers_count" if not star_signal or star_signal.detail.startswith("仓库公开 API") else "")
        hashes = report.facts.recent_commit_evidence
        add("commits", "近 30 天提交", report.facts.commits_30d,
            "match" if report.facts.commits_30d is not None else "insufficient",
            "公开默认分支提交接口覆盖完整的 30 天观测区间" if report.facts.commits_30d is not None
            else "30 天观测区间不完整", hashes, endpoint="commits")
        add("weeks", "近 90 天有提交的周数", report.facts.active_weeks_90d,
            "match" if report.facts.active_weeks_90d is not None else "insufficient",
            "公开默认分支提交接口覆盖完整的 90 天观测区间" if report.facts.active_weeks_90d is not None
            else "90 天观测区间不完整", hashes, endpoint="commits")

    commits = tuple(digest for signal in report.signals if signal.label == "已核验仓库的最近提交"
                    for digest in signal.evidence)
    if not commits and report.facts.latest_commit_at and repository_identity:
        commits = tuple(proof.sha256 for proof in report.evidence if proof.kind == "repository"
                        and urlsplit(proof.url).path.endswith("/commits"))
    releases = tuple(proof.sha256 for proof in report.evidence if proof.kind == "repository"
                     and urlsplit(proof.url).path.endswith("/releases")) if repository_identity else ()
    if repository_identity:
        for kind, label, value, hashes, anchor in (
            ("latest-commit", "最近提交", report.facts.latest_commit_at, commits, "JSON commit.committer.date"),
            ("latest-release", "最近发版", report.facts.latest_release_at, releases, "JSON published_at"),
        ):
            add(kind, label, value, "match" if value else "insufficient",
                "对应仓库公开接口的时间记录" if value else "本次未取得可用的时间记录",
                hashes, anchor=anchor, endpoint="commits" if kind == "latest-commit" else "releases")

    if report.kind == "award":
        proofs, reason = activity_proofs(report, claims)
        status = report.vitality
        if status in AFTER_AWARD and not proofs:
            status = "insufficient_evidence"
        claims.append(ClaimDecision(
            kind="activity", label="赛后开发活动", value=vitality_label(status),
            verdict="match" if proofs else "insufficient", evidence=proofs, decided_at=decided_at,
            reason=reason or "尚无可同时核对同一奖项日期、仓库归属和赛后记录的完整依据",
        ))
    return claims
