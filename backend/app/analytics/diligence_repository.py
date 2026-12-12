from __future__ import annotations

import base64
import binascii
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import PurePosixPath
from urllib.parse import quote, urlsplit

from app.analytics.award_state import COMMIT_OBSERVATION_FAILED, RELEASE_OBSERVATION_FAILED
from app.analytics.diligence_models import DiligenceFacts, DiligenceReport, DiligenceSignal, PublicLink, TeamEvidence
from app.analytics.diligence_sources import EvidenceReader
from app.connectors.common import query_url, valid_link
from app.connectors.global_sources.github_connector import site_repo_details
from app.fetching import FetchError
from app.provenance_gate import iso_utc, repo_identity
from app.research.activity import (
    COMMIT_PAGE_SIZE, INVALID_RELEASE, ROLLING_PERIOD, UNSUPPORTED_COVERAGE,
    commit_count_30d, has_next_page, latest_commit_by_week, observed_release_dates, parse_commit_page, same_endpoint,
)
from app.research.signals import license_review, timestamp
from app.search.papers import field_list, field_object, field_text

MANIFESTS = {"requirements.txt", "pyproject.toml", "package.json", "Cargo.toml", "go.mod"}
SOURCE_FAMILIES = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".c": "C", ".h": "C/C++ 头文件", ".hpp": "C++", ".cc": "C++", ".cxx": "C++", ".cpp": "C++",
    ".vue": "Vue", ".svelte": "Svelte", ".go": "Go", ".rs": "Rust", ".cs": "C#", ".java": "Java",
    ".kt": "Kotlin", ".swift": "Swift", ".rb": "Ruby", ".php": "PHP", ".sh": "Shell", ".ps1": "PowerShell",
    ".cu": "CUDA", ".scala": "Scala",
}
CODE_SUFFIXES = set(SOURCE_FAMILIES)
TEST_PATHS = {"test", "tests", "__tests__", "spec", "specs"}
CORE_PATHS = {"core", "engine", "kernel", "runtime", "compiler", "parser", "indexer", "scheduler", "storage", "database", "db"}
DATA_PATHS = {"dataset", "datasets", "eval", "evals", "evaluation", "pipeline", "pipelines", "benchmark", "benchmarks"}
IGNORED_PATHS = {"node_modules", "vendor", "dist", "third_party", "third-party", "build", "generated"}
MODEL_LIBRARIES = {"openai", "anthropic", "langchain", "ollama", "google-generativeai", "@google/generative-ai", "@ai-sdk/openai", "@anthropic-ai/sdk"}
EMAIL = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,32}$")
README_LINK = re.compile(r"\[[^\]\n]{1,120}\]\((https?://[^\s)<>\"']{5,500})\)|<(https?://[^\s<>]{5,500})>")
MARKERS = (
    ("定价页", re.compile(r"(?:/pricing(?:/|$)|\bpricing\b|定价)", re.I)),
    ("企业版", re.compile(r"\benterprise (?:plan|edition|tier)\b|企业版", re.I)),
    ("候补名单", re.compile(r"\bwaitlist\b|候补名单", re.I)),
    ("公开联系入口", re.compile(r"\bcontact us\b|mailto:|联系我们", re.I)),
)


def license_id(value: object) -> str:
    if isinstance(value, str):
        return value[:80]
    return field_text(field_object(value).get("spdx_id"))[:80]


def repo_endpoints(identity: tuple[str, str, str]) -> tuple[str, str]:
    host, owner, repo = identity
    api = "https://api.github.com" if host == "github.com" else "https://gitee.com/api/v5"
    return api, f"{api}/repos/{owner}/{repo}"


def decoded_file(payload: object) -> bytes | None:
    item = field_object(payload)
    content = item.get("content")
    if item.get("encoding") != "base64" or not isinstance(content, str) or len(content) > 900_000:
        return None
    try:
        return base64.b64decode("".join(content.split()), validate=True)
    except (ValueError, binascii.Error):
        return None


def file_snapshot(reader: EvidenceReader, url: str, label: str):
    value, _, doc = reader.optional_json(url, label + " · 接口原文")
    if not doc or not (body := decoded_file(value)):
        return "", None
    text = body.decode("utf-8", errors="replace")
    evidence = reader.record(replace(doc, body=body, content_type="text/plain", encoding="utf-8"), label, "repository")
    return text, evidence


def commercial_markers(readme: str, homepage: str) -> list[str]:
    results = [label for label, pattern in MARKERS if pattern.search(readme)]
    if homepage and (host := urlsplit(homepage).hostname):
        escaped = re.escape(host)
        if re.search(rf"https?://{escaped}(?=[/:\s<)>]|$)", readme, flags=re.I):
            results.append("项目公开主页 " + host)
    for match in README_LINK.finditer(readme):
        url = valid_link(next(group for group in match.groups() if group))
        if url and re.search(r"/(?:pricing|enterprise|waitlist|contact)(?:/|$)", urlsplit(url).path, flags=re.I):
            results.append(url)
    return list(dict.fromkeys(results))[:20]


def declared_dependencies(name: str, text: str) -> set[str]:
    if name == "package.json":
        try:
            item = field_object(json.loads(text))
        except (ValueError, RecursionError):
            return set()
        return {key.casefold() for field in ("dependencies", "peerDependencies", "optionalDependencies")
                for key in field_object(item.get(field))}
    if name == "requirements.txt":
        return {match[0].casefold() for line in text.splitlines()
                if (match := re.match(r"[A-Za-z0-9_.-]+", line.strip()))}
    if name == "pyproject.toml":
        import tomllib
        try:
            item = tomllib.loads(text)
        except ValueError:
            return set()
        deps = field_list(field_object(item.get("project")).get("dependencies"))
        poetry = field_object(field_object(field_object(item.get("tool")).get("poetry")).get("dependencies"))
        return {key.casefold() for key in poetry} | {match[0].casefold() for dep in deps
                                                    if isinstance(dep, str) and (match := re.match(r"[A-Za-z0-9_.-]+", dep))}
    return set()


def tree_signals(paths: list[str], complete: bool, dependencies: set[str], tree_hash: str,
                 manifest_hashes: list[str]) -> tuple[str, list[DiligenceSignal]]:
    files = [PurePosixPath(path) for path in paths if not IGNORED_PATHS.intersection(PurePosixPath(path).parts)]
    code = [path for path in files if path.suffix.casefold() in CODE_SUFFIXES]
    has_tests = any(TEST_PATHS.intersection(path.parts[:-1]) or path.name.startswith("test_")
                    or ".test." in path.name or path.name.endswith("_test.go") for path in code)
    deploy = [str(path) for path in files if path.name == "Dockerfile" or
              path.name.startswith(("docker-compose.", "compose.")) or ".github/workflows/" in str(path) or
              path.name in {".gitlab-ci.yml", "Jenkinsfile"}]
    useful = [path for path in code if not TEST_PATHS.intersection(path.parts[:-1])]
    core = sum(bool(CORE_PATHS.intersection(part.casefold() for part in path.parts[:-1])) for path in useful)
    pipeline = sum(bool(DATA_PATHS.intersection(part.casefold() for part in path.parts[:-1])) for path in useful)
    label = "目录样本" if not complete else "完整目录树"
    signals = [
        DiligenceSignal(label="源码文件", value=f"{len(code)} / {len(files)} · {label}",
                        detail="按文件扩展名统计，第三方、构建产物和生成目录不计入。", evidence=[tree_hash]),
        DiligenceSignal(label="核心实现与数据路径", value=f"核心目录 {core} · 数据/评测目录 {pipeline}",
                        detail="按目录命名统计，可指示代码布局。", evidence=[tree_hash]),
        DiligenceSignal(label="测试目录", value="观察到" if has_tests else "未在当前目录树中观察到",
                        detail="依据测试命名或目录存在性。", evidence=[tree_hash]),
        DiligenceSignal(label="部署与 CI", value=", ".join(deploy[:5]) or "未在当前目录树中观察到",
                        detail="列出公开目录中的部署配置路径。", evidence=[tree_hash]),
    ]
    if code:
        by_language = Counter(SOURCE_FAMILIES[path.suffix.casefold()] for path in code)
        top = by_language.most_common(3)
        other = len(code) - sum(count for _, count in top)
        if other:
            top.append(("其他", other))
        mix = " · ".join(f"{language} {count / len(code):.0%}" for language, count in top)
        signals.append(DiligenceSignal(label="技术栈构成", value=mix,
                                       detail=f"按{label}内 {len(code)} 个源码文件的扩展名计数。",
                                       evidence=[tree_hash]))
    if manifest_hashes:
        names = sorted(dependencies & MODEL_LIBRARIES)
        signals.append(DiligenceSignal(label="模型 SDK 清单", value=", ".join(names) or "已读清单未声明常见模型 SDK",
                                       detail="依据依赖声明。", evidence=manifest_hashes))
    shape = "工程形态待核实"
    if complete and files and not code:
        shape = "纯文档/资料列表"
    elif pipeline >= 2 and has_tests:
        shape = "含评测与数据管线应用"
    elif core >= 4 and has_tests:
        shape = "底层引擎/系统工程"
    elif complete and len(useful) <= 10 and len(dependencies & MODEL_LIBRARIES) == 1 and not core and not pipeline:
        shape = "早期原型/薄封装 Demo"
    return shape, signals


def profile(reader: EvidenceReader, api: str, username: str, role: str, provided_proof: str,
            initial_url: str, repo_url: str) -> TeamEvidence:
    data, proof, _ = reader.optional_json(f"{api}/users/{quote(username, safe='')}", f"公开档案 · {username}")
    entry = field_object(data)
    if proof and field_text(entry.get("login")).casefold() != username.casefold():
        entry, proof = {}, None
    source = proof.sha256 if proof else provided_proof
    links = []
    if proof:
        homepage = field_text(entry.get("blog"))
        if homepage and "://" not in homepage and "." in homepage.split("/")[0]:
            homepage = f"https://{homepage}"
        if homepage := valid_link(homepage):
            links.append(PublicLink(label="个人或机构主页", url=homepage, evidence_sha256=source))
        email = field_text(entry.get("email"))
        if EMAIL.fullmatch(email):
            links.append(PublicLink(label="档案公开联系邮箱", url=f"mailto:{email}", evidence_sha256=source))
        handle = field_text(entry.get("twitter_username"))
        if re.fullmatch(r"[A-Za-z0-9_]{1,20}", handle):
            links.append(PublicLink(label="档案公开 X 账号", url=f"https://x.com/{handle}", evidence_sha256=source))
    repositories = []
    items, repo_proof, _ = reader.optional_json(query_url(f"{api}/users/{quote(username, safe='')}/repos",
                                                          per_page=8, sort="updated"), f"公开代表仓 · {username}")
    if repo_proof:
        for item in field_list(items):
            row = field_object(item)
            url = field_text(row.get("html_url"))
            known = repo_identity(url) if valid_link(url) else None
            if (known and known[1].casefold() == username.casefold() and url.casefold() != repo_url.casefold()
                    and row.get("private") is False and row.get("fork") is False and valid_link(url)):
                repositories.append(PublicLink(label=field_text(row.get("name")) or known[2], url=url,
                                               evidence_sha256=repo_proof.sha256))
    return TeamEvidence(name=field_text(entry.get("name")) or username, role=role,
                        affiliation=field_text(entry.get("company")),
                        profile_url=valid_link(field_text(entry.get("html_url"))) or initial_url,
                        public_links=links, representative_repositories=repositories[:3], evidence_sha256=source)


def scan_repository(report: DiligenceReport, reader: EvidenceReader, identity: tuple[str, str, str]) -> str:
    api, base = repo_endpoints(identity)
    try:
        metadata, meta, _ = reader.json(base, "公开仓库元数据")
    except FetchError:
        return repository_page(report, reader, identity)
    data = field_object(metadata)
    provider = identity[0]
    canonical_url = valid_link(field_text(data.get("html_url")))
    canonical = repo_identity(canonical_url) if canonical_url else None
    if data.get("private") is not False or not canonical or tuple(x.casefold() for x in canonical) != tuple(x.casefold() for x in identity):
        raise FetchError("仓库响应无法确认公开仓库身份")
    report.url = f"https://{'github.com' if provider == 'github.com' else 'gitee.com'}/{canonical[1]}/{canonical[2]}"
    report.title = field_text(data.get("name")) or canonical[2]
    report.description = field_text(data.get("description"))[:2200]
    owner = canonical[1]
    homepage = valid_link(field_text(data.get("homepage")))
    stars = data.get("stargazers_count")
    lic = license_id(data.get("license"))
    report.facts = facts = DiligenceFacts(stars=stars if type(stars) is int and stars >= 0 else None,
                                         license=lic, license_review=license_review(lic), owner=owner, homepage=homepage)
    report.signals.append(DiligenceSignal(label="公开仓库", value=f"{canonical[1]}/{canonical[2]}",
                                          detail=f"首次发布时间 {field_text(data.get('created_at')) or '未披露'}",
                                          evidence=[meta.sha256]))
    if facts.stars is not None:
        report.signals.append(DiligenceSignal(label="星标观察值", value=str(facts.stars),
                                              detail="仓库公开 API 时点观测", evidence=[meta.sha256]))
    if facts.license:
        report.signals.append(DiligenceSignal(label="上游许可识别", value=facts.license,
                                              detail="以许可证原文继续核对适用条件。", evidence=[meta.sha256]))

    with ThreadPoolExecutor(max_workers=4) as pool:
        commits_future = pool.submit(reader.optional_json, query_url(base + "/commits", per_page=COMMIT_PAGE_SIZE), "默认分支近期公开提交")
        releases_future = pool.submit(reader.optional_json, query_url(base + "/releases", per_page=15), "公开 Release 列表")
        contributors_future = pool.submit(reader.optional_json, query_url(base + "/contributors", per_page=30), "公开贡献者列表")
        owner_task = pool.submit(profile, reader, api, owner, "仓库所有者", meta.sha256, f"https://{provider}/{owner}", report.url)
        commits_data, commits, commits_doc = commits_future.result()
        ordered = [row for row in field_list(commits_data) if isinstance(row, dict)]
        head = field_text(ordered[0].get("sha")) if ordered else ""
        if not re.fullmatch(r"[a-f0-9]{40,64}", head or ""):
            head = ""
        branch = field_text(data.get("default_branch"))
        ref = head or branch
        tree_sha = field_text(field_object(field_object(ordered[0].get("commit")).get("tree")).get("sha")) if ordered else ""
        tree_ref = tree_sha if re.fullmatch(r"[a-f0-9]{40,64}", tree_sha) else ref
        tree_task = pool.submit(reader.optional_json, query_url(base + "/git/trees/" + quote(tree_ref, safe=""), recursive=1),
                                "递归 Git 目录树") if tree_ref else None
        readme_url = query_url(base + "/readme", ref=ref) if ref else base + "/readme"
        readme_task = pool.submit(file_snapshot, reader, readme_url, "README 文件")
        release_data, releases, releases_doc = releases_future.result()
        contributors_data, contributors, _ = contributors_future.result()
        team = [owner_task.result()]
        contributors_rows = [row for row in field_list(contributors_data) if isinstance(row, dict)]
        for row in contributors_rows[:3]:
            login = field_text(row.get("login"))
            if contributors and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", login) and login.casefold() != owner.casefold():
                team.append(profile(reader, api, login, "公开提交贡献者", contributors.sha256,
                                    f"https://{provider}/{login}", report.url))
        report.team = team
        readme, readme_proof = readme_task.result()
        tree_data, tree, _ = tree_task.result() if tree_task else (None, None, None)
        paths = [field_text(row.get("path")) for row in field_list(field_object(tree_data).get("tree"))
                 if isinstance(row, dict) and row.get("type") == "blob" and row.get("mode") != "120000"
                 and field_text(row.get("path"))]
        complete = bool(tree and isinstance(field_object(tree_data).get("tree"), list) and field_object(tree_data).get("truncated") is False)
        manifests = sorted((path for path in paths if PurePosixPath(path).name in MANIFESTS
                            and not IGNORED_PATHS.intersection(PurePosixPath(path).parts) and path.count("/") <= 2),
                           key=lambda item: (item.count("/"), item))[:7]
        if not tree and ref:
            manifests = sorted(MANIFESTS)
        futures = {manifest: pool.submit(file_snapshot, reader,
                                         query_url(base + "/contents/" + quote(manifest, safe="/"), ref=ref),
                                         f"依赖清单 · {manifest}") for manifest in manifests if ref}
        dependencies = set()
        manifest_hashes = []
        for manifest, future in futures.items():
            text, proof = future.result()
            if proof:
                manifest_hashes.append(proof.sha256)
                dependencies.update(declared_dependencies(PurePosixPath(manifest).name, text))
                report.signals.append(DiligenceSignal(label="依赖文件", value=manifest, detail="已保存原始文件", evidence=[proof.sha256]))

    if tree and isinstance(field_object(tree_data).get("tree"), list):
        report.shape, signals = tree_signals(paths, complete, dependencies, tree.sha256, manifest_hashes)
        report.signals.extend(signals)
        report.signals.append(DiligenceSignal(label="树分支证据", value=tree_ref,
                                              detail="SHA 或上游公开分支 ref", evidence=[tree.sha256]))
    if readme_proof:
        facts.readme_sha256 = readme_proof.sha256
        facts.readme_signals = commercial_markers(readme, facts.homepage)
        contacts = []
        for email in dict.fromkeys(re.findall(r"mailto:([^?\s<>)]+)", readme, re.I)):
            if EMAIL.fullmatch(email):
                contacts.append(PublicLink(label="README 公开联系邮箱", url=f"mailto:{email}", evidence_sha256=readme_proof.sha256))
        for match in README_LINK.finditer(readme):
            link = valid_link(next(group for group in match.groups() if group))
            target = urlsplit(link)
            host = (target.hostname or "").removeprefix("www.")
            if ((host in {"x.com", "twitter.com"} and re.fullmatch(r"/[A-Za-z0-9_]{1,20}/?", target.path))
                    or (host == "zhihu.com" and re.fullmatch(r"/(?:people|org)/[^/]+/?", target.path))
                    or (host == "space.bilibili.com" and re.fullmatch(r"/[0-9]+/?", target.path))):
                contacts.append(PublicLink(label="README 公开主页", url=link, evidence_sha256=readme_proof.sha256))
        # The README speaks for the repository, and need not belong to the named owner.
        if contacts:
            report.team.append(TeamEvidence(name=report.title, role="项目公开联系渠道", public_links=contacts[:8],
                                            evidence_sha256=readme_proof.sha256))
    now = timestamp(report.captured_at)
    facts.activity_observed_at = report.captured_at if now else ""
    if not now:
        facts.activity_limits.append("观测时刻缺少有效时区")
    elif commits and commits_doc:
        page = parse_commit_page(commits_doc, commits_data, endpoint=base + "/commits", now=now)
        if page.dates:
            facts.latest_commit_at = iso_utc(max(page.dates))
            report.signals.append(DiligenceSignal(label="默认分支最近观测提交", value=facts.latest_commit_at,
                                                  detail=ROLLING_PERIOD, evidence=[commits.sha256]))
        if page.limits:
            facts.activity_limits.extend(page.limits)
        elif provider == "github.com":
            facts.commits_30d = commit_count_30d(page.dates, now)
            facts.active_weeks_90d = len(latest_commit_by_week(page.dates, now))
            facts.recent_commit_evidence.append(commits.sha256)
            for label, value in (("默认分支近 30 日提交", facts.commits_30d),
                                 ("默认分支近 90 日有提交的周数", facts.active_weeks_90d)):
                report.signals.append(DiligenceSignal(label=label, value=str(value), detail=ROLLING_PERIOD,
                                                      evidence=[commits.sha256]))
        else:
            facts.activity_limits.append(UNSUPPORTED_COVERAGE)
    else:
        facts.activity_limits.append(COMMIT_OBSERVATION_FAILED)
    if now and releases and releases_doc and same_endpoint(releases_doc, base + "/releases"):
        dated_releases, valid = observed_release_dates(release_data, now)
        if not valid:
            facts.activity_limits.append(INVALID_RELEASE)
        if isinstance(release_data, list) and (len(release_data) >= 15 or has_next_page(releases_doc)):
            facts.activity_limits.append("公开发版仅覆盖当前分页")
        tagged = [(stamp, row) for stamp, row in dated_releases if field_text(row.get("tag_name"))]
        tagged.sort(key=lambda pair: pair[0], reverse=True)
        if dated_releases:
            facts.latest_release_at = iso_utc(max(stamp for stamp, _ in dated_releases))
        if isinstance(release_data, list):
            facts.releases = [field_text(row.get("tag_name")) for _, row in tagged]
        if tagged:
            _, newest = tagged[0]
            facts.latest_release = field_text(newest.get("tag_name"))
            marker = newest.get("prerelease")
            facts.latest_release_kind = "prerelease" if marker is True else "release" if marker is False else ""
        label = f"{facts.latest_release} · 预发布" if facts.latest_release_kind == "prerelease" else facts.latest_release
        report.signals.append(DiligenceSignal(label="公开发布", value=label or facts.latest_release_at or "未观测到有效发版",
                                              detail="按当前采集页的有效发布时间排序。", evidence=[releases.sha256]))
    else:
        facts.activity_limits.append(RELEASE_OBSERVATION_FAILED)
    totals = [row.get("contributions") for row in contributors_rows]
    if contributors and totals and all(type(value) is int and value > 0 for value in totals):
        share = round(max(totals) / sum(totals) * 100, 1)
        report.signals.append(DiligenceSignal(label="头部贡献者样本占比", value=f"{share:g}%",
                                              detail=f"按公开响应的 {len(totals)} 人贡献样本计算。", evidence=[contributors.sha256]))
    return readme


def repository_page(report: DiligenceReport, reader: EvidenceReader, identity: tuple[str, str, str]) -> str:
    from bs4 import BeautifulSoup

    url = "https://" + "/".join(identity)
    document = reader.get(url)
    if identity[0] == "gitee.com" and document.content_type in {"text/plain", "text/markdown"}:
        return gitee_text_page(report, reader, document, identity)
    if not (site := site_repo_details(document, identity)):
        raise FetchError("仓库 API 与公开页面均未提供可核验项目正文")
    proof = reader.record(document, "公开仓库页面快照", "repository")
    report.url = url
    report.title = identity[2]
    report.description = site.summary
    report.facts = DiligenceFacts(owner=identity[1], latest_commit_at=site.telemetry.last_commit_iso,
                                   activity_observed_at=report.captured_at,
                                   activity_limits=[COMMIT_OBSERVATION_FAILED, RELEASE_OBSERVATION_FAILED])
    report.signals.append(DiligenceSignal(label="公开仓库", value="/".join(identity[1:]),
                                          detail="仓库网页已验证，仓库 API 未返回可核验数据。", evidence=[proof.sha256]))
    soup = BeautifulSoup(document.body, "html.parser", from_encoding=document.encoding)
    leaves = set()
    for tag in soup.find_all("a", href=True):
        href = str(tag["href"])
        project = "/" + "/".join(identity[1:]) + "/blob/"
        if href.startswith(project) and "/" in href[len(project):]:
            _branch, path = href[len(project):].split("/", 1)
            if path:
                leaves.add(path)
    if leaves:
        report.shape, signals = tree_signals(sorted(leaves), False, set(), proof.sha256, [])
        report.signals.extend(signals)
    return ""


def gitee_text_page(report: DiligenceReport, reader: EvidenceReader, document, identity: tuple[str, str, str]) -> str:
    """Handle Gitee's public repository text representation without filling unavailable API fields."""
    canonical = repo_identity(document.url)
    readme_heading = re.search(br"^## README[ \t]*\r?$", document.body, re.M)
    preamble = document.body[:readme_heading.start()] if readme_heading else document.body
    header = preamble[:4096].decode(document.encoding or "utf-8", errors="replace")
    path = re.search(r"^\*\*Repository Path\*\*:[ \t]*([\w.-]+/[\w.-]+)[ \t]*\r?$", header, re.M)
    if (canonical is None or tuple(part.casefold() for part in canonical) != tuple(part.casefold() for part in identity)
            or path is None or path[1].casefold() != "/".join(identity[1:]).casefold()
            or not re.search(r"^## Basic Information[ \t]*\r?$", header, re.M)
            or not re.search(r"^## Statistics[ \t]*\r?$", header, re.M)):
        raise FetchError("Gitee 文本响应未能核验公开仓库身份")
    proof = reader.record(document, "Gitee 公开仓库文本原文", "repository")

    def field(name: str) -> str:
        match = re.search(rf"^- \*\*{re.escape(name)}\*\*:[ \t]*([^\r\n]+)\r?$", header, re.M)
        return field_text(match[1]) if match else ""

    report.url = "https://" + "/".join(identity)
    report.title = field("Project Name") or identity[2]
    report.description = field("Description")[:2200]
    lic = field("License")
    if lic.casefold() in {"unknown", "none", "no license", "not specified", "-"}:
        lic = ""
    star_text = field("Stars")
    stars = int(star_text.replace(",", "")) if re.fullmatch(r"(?:[0-9]{1,18}|[0-9]{1,3}(?:,[0-9]{3}){1,5})", star_text) else None
    report.facts = DiligenceFacts(
        owner=identity[1], license=lic, license_review=license_review(lic),
        homepage=valid_link(field("Homepage")), stars=stars, activity_observed_at=report.captured_at,
        activity_limits=[COMMIT_OBSERVATION_FAILED, RELEASE_OBSERVATION_FAILED],
    )
    report.signals.append(DiligenceSignal(
        label="公开仓库", value="/".join(identity[1:]), detail="Gitee 公开文本页已核验。目录树和提交记录需要 API 证据。",
        evidence=[proof.sha256],
    ))
    if stars is not None:
        report.signals.append(DiligenceSignal(label="星标观察值", value=str(stars), detail="公开仓库文本页的 Stars 字段",
                                              evidence=[proof.sha256]))
    if lic:
        report.signals.append(DiligenceSignal(label="上游许可识别", value=lic, detail="来自 Gitee 公开仓库文本页",
                                              evidence=[proof.sha256]))
    readme = document.body[readme_heading.end():].lstrip(b"\r\n") if readme_heading else b""
    if readme.strip():
        readme_proof = reader.record(replace(document, body=readme), "Gitee 页面 README 内容段", "repository", anchor="README")
        text = readme.decode(document.encoding or "utf-8", errors="replace")
        report.facts.readme_sha256 = readme_proof.sha256
        report.facts.readme_signals = commercial_markers(text, report.facts.homepage)
        return text
    return ""
