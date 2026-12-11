"""Classify only the public identity and content evidence present in a card."""
import os
import re
import sqlite3
from typing import Literal
from urllib.parse import urlsplit

from app.provenance_gate import repo_identity
from app.schemas import IntelligenceRecord

NoiseCategory = Literal["early", "major_org", "resource_list", "unreviewed"]
RepositorySet = frozenset[tuple[str, str, str]]
MAJOR_OWNERS = frozenset("""
google google-deepmind google-research microsoft azure meta-llama facebookresearch facebook pytorch
openai anthropics alibaba alibaba-damo-academy modelscope tencent tencentcloud bytedance
huggingface apple nvidia aws awslabs amazon intel baidu paddlepaddle huawei asc-end ascend
amzn ibm netflix uber tesla xai deepseek-ai databricks cloudflare github gitlab
""".split())
RESOURCE = re.compile(
    r"(?:^|[\s/_.-])(?:awesome(?:[\s_.-]|$)|leetcode(?:[\s_.-]|$)|interview[-_ ](?:prep|questions)"
    r"|cheat[-_ ]?sheet|coding[-_ ]interview|free[-_ ]programming[-_ ]books)"
    r"|面试八股|刷题(?:库|合集)|面试题(?:库|汇总)|资源导航|教程合集|电子书(?:合集|下载)|资料汇总|精选资源",
    re.IGNORECASE,
)
ACADEMIC_HOST = re.compile(r"(?:^|\.)(?:edu(?:\.[a-z]{2})?|ac\.[a-z]{2})$", re.I)


def organization_names() -> frozenset[str]:
    extra = os.environ.get("PROOFVAULT_MAJOR_REPOSITORY_OWNERS", "")
    return MAJOR_OWNERS.union(value.strip().casefold() for value in extra.split(",") if value.strip())


def known_documentation(db: sqlite3.Connection) -> RepositorySet:
    rows = db.execute("""
        SELECT json_extract(entry_json, '$.report.url') FROM workspace_entries
        WHERE json_extract(entry_json, '$.report.shape') = '纯文档/资料列表'
    """).fetchall()
    return frozenset(tuple(part.casefold() for part in key)
                     for row in rows if row[0] and (key := repo_identity(row[0])))


def category_for(*, title: str, urls: tuple[str, ...], summary: str = "", verified_award: bool = False,
                 verified_identity: bool = False, documentation_repos: RepositorySet = frozenset()) -> NoiseCategory:
    repositories = [ref for url in urls if (ref := repo_identity(url))]
    organizations = organization_names()
    if any(ref[1].casefold() in organizations for ref in repositories):
        return "major_org"
    if (any(tuple(part.casefold() for part in ref) in documentation_repos for ref in repositories)
            or any(RESOURCE.search(value) for value in (title, *(ref[2] for ref in repositories)))):
        return "resource_list"
    if verified_award:
        return "early"
    for url in urls:
        if ACADEMIC_HOST.search(urlsplit(url).hostname or ""):
            if verified_identity or any(term in summary.casefold() for term in ("实验室", "lab", "project", "项目")):
                return "early"
    if repositories and (verified_identity or len(summary.strip()) >= 18):
        # The classifier describes repository provenance. It does not assign investment quality.
        return "early"
    return "unreviewed"


def project_category(record: IntelligenceRecord, documentation_repos: RepositorySet = frozenset()) -> NoiseCategory:
    repo_url = record.github.url or (record.paper.code_url if record.paper else "")
    repository = (repo_url,) if repo_url else ()
    sources = tuple(source.url for source in record.sources)
    return category_for(
        title=record.name,
        urls=repository or sources,
        summary=record.summary,
        verified_award=record.section == "awards" and bool(record.award.tier),
        verified_identity=bool(record.github.url or record.paper),
        documentation_repos=documentation_repos,
    )
