import base64
import binascii
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from app.analytics.award_claims import AwardFinding, AwardScope, exact_key
from app.analytics.diligence_models import DiligenceReport, DiligenceSignal, RelatedEvidence, TeamEvidence
from app.analytics.diligence_sources import EvidenceReader
from app.connectors.common import valid_link
from app.connectors.global_sources.devpost_community_connector import (
    devpost_article,
    devpost_event_links,
    devpost_event_url,
    is_devpost_project,
)
from app.fetching import FetchError, FetchedDocument
from app.provenance_gate import normalize_text, parse_timestamp, repo_identity
from app.research.enrichment import canonical_url, entity_key, linked_targets
from app.research.models import Association, ResearchItem


def same_event_page(reader: EvidenceReader, event: str, path: str) -> FetchedDocument | None:
    link = valid_link(path, event)
    if not devpost_event_url(link) or urlsplit(link).hostname != urlsplit(event).hostname:
        return None
    try:
        document = reader.fetcher.get(link)
    except FetchError:
        return None
    if urlsplit(document.url).hostname != urlsplit(event).hostname or not devpost_event_url(document.url):
        return None
    return document


def read_soup(document: FetchedDocument) -> BeautifulSoup:
    return BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)


def read_award_date(reader: EvidenceReader, event: str, project_url: str, observed_at: str):
    with ThreadPoolExecutor(max_workers=3) as workers:
        paths = ("/project-gallery", "/details/dates", "/updates")
        gallery, schedule, updates = list(workers.map(lambda path: same_event_page(reader, event, path), paths))
    if not gallery or not schedule or not updates:
        return "", []
    row = None
    for tag in read_soup(gallery).select('a[href*="/software/"]'):
        link = valid_link(str(tag["href"]), gallery.url)
        if not is_devpost_project(link) or canonical_url(link) != canonical_url(project_url):
            continue
        row = tag if tag.select_one(".winner, .winner-badge, .winner-label") else tag.find_parent("article")
        if row and row.select_one(".winner, .winner-badge, .winner-label"):
            break
        row = None
    if not row:
        return "", []
    for tr in read_soup(schedule).select("tr"):
        cells = tr.find_all("td", recursive=False)
        if not cells or entity_key(cells[0].get_text(" ", strip=True)) not in {"winnersannounced", "winnersannouncement"}:
            continue
        stamp_node = tr.select_one("[data-iso-date]")
        if not stamp_node:
            continue
        stamp = str(stamp_node.get("data-iso-date", ""))
        try:
            actual = datetime.fromisoformat(stamp)
            if actual.tzinfo is None or actual > parse_timestamp(observed_at):
                continue
        except ValueError:
            continue
        # The schedule alone can slip. Also require a posted winner recap for
        # this organizer and an actual winner badge for this project in its gallery.
        for heading in read_soup(updates).select("h2 a, h3 a"):
            title = normalize_text(heading.get_text(" ", strip=True))
            if not re.search(r"\b(?:meet the winners|the winners are|congrats to the winners|congratulations to the winners)\b", title, re.I):
                continue
            posted = same_event_page(reader, event, str(heading.get("href", "")))
            if not posted or not read_soup(posted).select_one("#main h2"):
                continue
            proofs = [
                reader.record(gallery, "主办方正式获奖作品列表", "notice", quote=normalize_text(row.get_text(" ", strip=True))[:320]),
                reader.record(schedule, "主办方公布获奖日", "notice", quote=normalize_text(tr.get_text(" ", strip=True)) + " · " + stamp),
                reader.record(posted, "主办方已发布获奖结果", "notice", quote=title),
            ]
            return actual.date().isoformat(), proofs
    return "", []


def read_submission(report: DiligenceReport, reader: EvidenceReader, document: FetchedDocument,
                    award_scope: AwardScope | None = None, tier: str = "") -> tuple[ResearchItem, set[str]]:
    article = devpost_article(document)
    if not article.award.tier:
        raise FetchError("公开作品页尚未提供可核验的奖项")
    soup = read_soup(document)
    report.title, report.url, report.description = article.name, document.url, article.summary
    report.shape, report.award_status = "正式获奖作品", "confirmed"
    people = list(dict.fromkeys(name for tag in soup.select("#app-team a.user-profile-link")
                               if (name := normalize_text(tag.get_text(" ", strip=True))) and len(name) <= 160))
    event_links = devpost_event_links(soup, document.url)
    events = dict(event_links)
    for index, marker in enumerate(soup.select(".software-list-content li > .winner"), start=1):
        group = marker.find_parent(class_="software-list-content")
        heading = group.select_one("p a") if group else None
        event_name = normalize_text(heading.get_text(" ", strip=True)) if heading else ""
        if event_name not in events:
            continue
        award = normalize_text(marker.parent.get_text(" ", strip=True))
        prize = normalize_text(award[len(marker.get_text(" ", strip=True)):]) or "Winner"
        source = reader.record(document, "Devpost 获奖作品原文", "notice", anchor=f"award={index}",
                               quote=f"{article.name} · {event_name} · {award}")
        report.evidence.append(source)
        report.award_findings.append(AwardFinding(event=event_name, tier=prize[:180], state="final", people=people,
                                                   anchor=source.anchor, evidence=[source.sha256]))
    if not report.award_findings:
        source = reader.record(document, "Devpost 获奖作品原文", "notice", quote=article.evidence[0].source.quote)
        report.evidence.append(source)
        if article.award.event and len(events) == 1:
            report.award_findings.append(AwardFinding(event=article.award.event, tier=article.award.tier,
                                                       state="final", people=people, evidence=[source.sha256]))
    event_scope = AwardScope(award_scope.event, track=award_scope.track) if award_scope else None
    selection = next((candidate for candidate in report.award_findings
                      if event_scope and event_scope.matches(candidate.scope) and exact_key(tier) == exact_key(candidate.tier)), None)
    report.award_tier, report.award_event = ((selection.tier, selection.event) if selection else
                                           (article.award.tier, article.award.event))
    selected = selection or next((row for row in report.award_findings
                                  if row.event == report.award_event and row.tier == report.award_tier), None)
    source = next((proof for proof in report.evidence if selected and proof.anchor == selected.anchor), report.evidence[0])
    report.signals.append(DiligenceSignal(label="正式奖项", value=report.award_tier, detail=report.award_event, evidence=[source.sha256]))
    # A shared display name cannot select between different organizers or editions.
    hosts = {urlsplit(link).hostname for name, link in event_links if name == report.award_event}
    event = events.get(report.award_event, "")
    if event and selected and len(hosts) == 1:
        report.award_date, proofs = read_award_date(reader, event, document.url, document.fetched_at)
        report.event_date = report.award_date
        report.evidence.extend(proofs)
        if proofs:
            for finding in report.award_findings:
                if finding.event == report.award_event:
                    finding.year = report.award_date[:4]
            report.record_award_date(source, proofs)
    report.team = [TeamEvidence(name=name, role="获奖作品公开团队成员", evidence_sha256=source.sha256) for name in people]
    item = ResearchItem(id=report.key, title=article.name, region="global", status="confirmed", event=report.award_event,
                        captured_at=document.fetched_at, award_date=report.award_date, tier=report.award_tier,
                        description=article.summary, people=people, evidence=report.evidence)
    # Only the submitted project links are eligible for official mutual-link verification.
    links = {canonical_url(url) for tag in soup.select('#app-links a[href], #app-details-left a[href], #app-details-right a[href]')
             if (url := valid_link(str(tag["href"]), document.url)) and repo_identity(url)}
    if not links:
        links = linked_targets(document).intersection({canonical_url(link) for link in article.links if repo_identity(link)})
    return item, links


def mutual_submission_links(report: DiligenceReport, reader: EvidenceReader, official_links: set[str]) -> list[Association]:
    verified = []
    for path in sorted(official_links)[:4]:
        url = "https://" + path
        identity = repo_identity(url)
        if not identity:
            continue
        host, owner, repository = identity
        api = "https://api.github.com" if host == "github.com" else "https://gitee.com/api/v5"
        endpoint = f"{api}/repos/{owner}/{repository}/readme"
        payload, proof, _ = reader.optional_json(endpoint, "提交作品链接的公开 README 原文")
        if not isinstance(payload, dict) or not proof or payload.get("encoding") != "base64":
            continue
        try:
            body = base64.b64decode(payload.get("content", "").replace("\n", ""), validate=True).decode("utf-8")
        except (AttributeError, TypeError, UnicodeError, binascii.Error):
            continue
        source = next((link for link in re.findall(r"https://[^\s)\]<>]+", body) if is_devpost_project(link)
                       and canonical_url(link) == canonical_url(report.url)), "")
        if not source:
            continue
        evidence = proof.model_copy(update={"quote": source})
        report.evidence.append(evidence)
        reason = "获奖作品提交页列出该仓库，仓库 README 反向链接同一获奖作品"
        report.related.append(RelatedEvidence(title=repository, url=url, kind="repository", status="verified",
                                              reason=reason, evidence_sha256=evidence.sha256))
        verified.append(Association(url=url, title=repository, kind="repository", status="verified", reason=reason))
    return verified
