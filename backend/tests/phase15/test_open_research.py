from app.fetching import FetchedDocument
from app.research.repository_links import extract_repository_links, repository_link


def test_article_exposes_only_explicit_public_code_links():
    article = """<header><a href="https://github.com/not/site">Header</a></header>
    <article>
      <a href="https://github.com/Example/Lab/tree/main">代码</a>
      <a href="//gitee.com/organization/tool.git?utm=feed">复现</a>
      <p>实现 github.com/example/lab，论文 github.com/other/code。</p>
      <p>不是代码 https://github.com/topics/robotics 和 https://github.com/abc/def/issues/1</p>
      <script>var raw = "https://github.com/private/script";</script>
    </article>"""
    assert extract_repository_links(article) == (
        "https://github.com/Example/Lab", "https://gitee.com/organization/tool",
        "https://github.com/other/code",
    )
    assert not repository_link("https://github.com@localhost/example/project")
    assert not repository_link("https://github.com:8443/example/project")


def test_open_repository_disclosure_keeps_unverified_award_a_lead(client):
    source = client.app.state.research
    url = "https://github.com/team-x/public-agent"
    now = "2026-11-01T10:00:00+00:00"
    document = FetchedDocument(url, b"Public source code metadata.", "application/json", "utf-8", 200, "", now)
    from app.research.enrichment import make_proof

    proof = make_proof(source.snapshots, document, "代码仓 API", "repository")
    assert source.store_open_repository(
        url, "Public Agent", "AdventureX", "一等奖", "团队自述", "获奖仓反查", [proof],
        latest_commit=now,
    )
    assert source.store_open_repository(
        url, "Public Agent", "AdventureX", "一等奖", "团队自述", "获奖仓反查", [proof],
    )
    response = client.get("/api/v1/research").json()
    assert response["total"] == 1
    row = response["items"][0]
    assert row["status"] == "lead" and row.get("awardDate", "") == ""
    assert row["reportedCompetitionResult"] == "一等奖"
    assert row["repositoryLatestCommitAt"] == now
    assert row["signals"]["vitality"] == "insufficient_evidence"
    assert row["associations"][0]["status"] == "candidate"
    assert client.get(f"/api/v1/research/snapshots/{proof.sha256}").content == document.body
