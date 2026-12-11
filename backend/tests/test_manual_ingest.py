import gzip
from datetime import UTC, datetime, timedelta
from io import BytesIO

import httpx
import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.provenance_gate import iso_utc

BASE = "/api/v1"
DOC_URL = "https://docs.python.org/proofvault-fixture/"
PDF_URL = "https://www.w3.org/proofvault-fixture.pdf"
ARTICLE = """
<html><head><title>Fixture Documentation</title></head>
<body><header><p>Global documentation navigation</p></header>
<main><article><h1>Project evidence manual</h1>
<p>The archive captures evidence directly from publicly accessible project sources.</p>
</article></main></body></html>
"""


def two_page_pdf() -> bytes:
    output = BytesIO()
    with PdfWriter() as writer:
        for text in ("ProofVault fixture first page only", "ProofVault fixture second page original evidence"):
            page = writer.add_blank_page(400, 200)
            font = DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            })
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 30 160 Td ({text}) Tj ET".encode("ascii"))
            page.replace_contents(stream)
        writer.write(output)
    return output.getvalue()


def test_manual_html_redirect_pdf_anchor_and_repeat_curation(mock_client, data_dir):
    pdf = two_page_pdf()
    requests = []

    def handler(request):
        requests.append(str(request.url))
        assert request.headers["user-agent"].startswith("ProofVault/")
        if request.url.host == "www.w3.org":
            return httpx.Response(200, content=pdf, headers={"content-type": "application/pdf"})
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": DOC_URL})
        return httpx.Response(200, html=ARTICLE)

    payload = {"url": "https://docs.python.org/start", "extraUrls": [PDF_URL + "#page=2"],
               "region": "cn", "topic": "资料溯源"}
    with mock_client(handler) as client:
        response = client.post(f"{BASE}/projects/manual", json=payload)
        assert response.status_code == 200, response.text
        project = response.json()
        assert project["name"] == "Project evidence manual"
        assert project["region"] == "cn"
        assert project["github"]["url"] == ""
        assert project["sources"][0]["url"] == DOC_URL
        assert project["sources"][0]["quote"].startswith("Project evidence manual")
        pdf_source = project["sources"][1]
        assert pdf_source["url"] == PDF_URL + "#page=2"
        assert pdf_source["quote"] == "ProofVault fixture second page original evidence"
        assert "first page" not in (data_dir / pdf_source["snapshotPath"]).read_text()
        assert len(requests) == 3
        assert client.patch(f"{BASE}/projects/{project['id']}/curation", json={"notes": "保留"}).status_code == 200
        repeated = client.post(f"{BASE}/projects/manual", json=payload).json()
        assert repeated["id"] == project["id"]
        assert repeated["curation"]["notes"] == "保留"
        assert repeated["createdAt"] == project["createdAt"]
        assert client.get(f"{BASE}/health").json()["dbProjectsCount"] == 1


@pytest.mark.parametrize(("host", "api_prefix", "region"), [
    ("github.com", "https://api.github.com/repos", "global"),
    ("gitee.com", "https://gitee.com/api/v5/repos", "cn"),
])
def test_manual_verified_repository_metadata_and_commit(mock_client, data_dir, host, api_prefix, region):
    commit_iso = iso_utc(datetime.now(UTC) - timedelta(days=1))
    repo_url = f"https://{host}/fixture/project"
    known_endpoint = f"{api_prefix}/fixture/project"
    token = "ghp_fixture_do-not-leak_9a2F"

    def handler(request):
        url = str(request.url)
        if url == repo_url:
            assert "authorization" not in request.headers
            return httpx.Response(200, html=ARTICLE)
        if host == "github.com":
            assert request.headers["authorization"] == f"Bearer {token}"
        else:
            assert "authorization" not in request.headers
        if url == known_endpoint:
            return httpx.Response(200, json={
                "private": False, "html_url": repo_url, "full_name": "fixture/project",
                "description": "A reproducible engineering fixture",
                "stargazers_count": 871, "forks_count": 43, "open_issues_count": 9,
                "license": {"spdx_id": "Apache-2.0"}, "language": "Python",
                "temp_clone_token": "should-never-be-archived",
            })
        assert url == known_endpoint + "/commits?per_page=1"
        return httpx.Response(200, json=[{
            "sha": "abcd4567",
            "commit": {"committer": {"date": commit_iso}, "message": "First test release"},
        }])

    with mock_client(handler) as client:
        assert client.put(f"{BASE}/settings", json={"githubToken": token}).status_code == 200
        response = client.post(f"{BASE}/projects/manual", json={"url": repo_url})
    assert response.status_code == 200, response.text
    record = response.json()
    assert record["region"] == region
    github = record["github"]
    assert github["url"] == repo_url and github["hasRepo"] is True
    assert (github["stars"], github["forks"], github["issues"]) == (871, 43, 9)
    assert github["lastCommitIso"] == commit_iso and github["postAwardActive"] is False
    assert record["vitality"] == "recent_activity_award_date_unknown"
    assert github["stack"] == ["Python"] and github["license"] == "Apache-2.0"
    assert len(record["sources"]) == 3 and record["sources"][1]["url"] == known_endpoint
    assert all((data_dir / source["snapshotPath"]).is_file() for source in record["sources"])
    for source in record["sources"]:
        content = (data_dir / source["snapshotPath"]).read_text()
        assert token not in content and "should-never-be-archived" not in content


def test_manual_collects_explicit_repository_and_award_associations(mock_client):
    repo = "https://github.com/proofvault/project"
    notice = "https://www.w3.org/award-results"

    def handler(request):
        url = str(request.url)
        if url == DOC_URL:
            links = f'<a href="{repo}">Repository</a><a href="{notice}">Award results</a>'
            return httpx.Response(200, html=ARTICLE.replace("</article>", links + "</article>"))
        if url in {repo, notice}:
            return httpx.Response(200, text="The event results include a supporting public document.")
        assert request.url.host == "api.github.com"
        return httpx.Response(429)

    with mock_client(handler) as client:
        response = client.post(f"{BASE}/projects/manual", json={"url": DOC_URL})
        assert response.status_code == 200, response.text
        assert {source["url"] for source in response.json()["sources"]} == {DOC_URL, repo, notice}
        assert response.json()["github"]["hasRepo"] is False


def test_manual_repo_falls_back_to_verified_api_and_reuses_id_when_site_recovers(mock_client):
    url = "https://github.com/fixture/project"
    api = "https://api.github.com/repos/fixture/project"
    available = False
    calls = []

    def serve(request):
        target = str(request.url)
        calls.append(target)
        if target == url:
            return httpx.Response(200, html=ARTICLE) if available else httpx.Response(503)
        if target == api:
            return httpx.Response(200, json={
                "html_url": url, "description": "This project publishes public source evidence.", "stargazers_count": 8,
            })
        return httpx.Response(404)

    with mock_client(serve) as client:
        first = client.post(f"{BASE}/projects/manual", json={"url": url})
        assert first.status_code == 200, first.text
        item = first.json()
        assert item["name"] == "fixture/project" and item["github"]["stars"] == 8
        assert item["summary"] == "This project publishes public source evidence."
        assert [source["url"] for source in item["sources"]] == [api]
        assert calls.count(api) == 1
        available = True
        again = client.post(f"{BASE}/projects/manual", json={"url": url}).json()
        assert again["id"] == item["id"] and again["sources"][0]["url"] == url


@pytest.mark.parametrize(("host", "region"), [
    ("m.bilibili.com", "cn"), ("www.bilibili.com", "cn"), ("notbilibili.com", "global"),
])
def test_manual_auto_region_uses_domestic_platform_domains(mock_client, host, region):
    with mock_client(lambda request: httpx.Response(200, html=ARTICLE)) as client:
        response = client.post(f"{BASE}/projects/manual", json={"url": f"https://{host}/video/fixture"})
        assert response.status_code == 200
        assert response.json()["region"] == region


def test_github_token_stays_off_other_origins_after_api_redirect(mock_client):
    repo_url = "https://github.com/fixture/project"
    token = "ghp_fixture_not-for-other-websites_1234"

    def handler(request):
        if request.url.host == "api.github.com":
            assert request.headers["authorization"] == f"Bearer {token}"
            return httpx.Response(302, headers={"location": "https://www.python.org/metadata"})
        assert "authorization" not in request.headers
        if request.url.host == "www.python.org":
            return httpx.Response(200, json={"html_url": repo_url, "stargazers_count": 9001})
        return httpx.Response(200, html=ARTICLE)

    with mock_client(handler) as client:
        client.put(f"{BASE}/settings", json={"githubToken": token})
        response = client.post(f"{BASE}/projects/manual", json={"url": repo_url})
        assert response.status_code == 200, response.text
        assert response.json()["github"]["url"] == ""


@pytest.mark.parametrize(("scenario", "error"), [
    ("missing", "HTTP 404"), ("empty", "可引用原文"), ("unauthorized", "HTTP 403"),
    ("timeout", "超时"), ("wrong-extra", "extraUrls[0]"),
    ("placeholder", "占位"), ("invalid-redirect", "占位"), ("big", "8 MiB"),
    ("challenge-title", "访问验证"), ("challenge-header", "访问验证"),
])
def test_manual_rejects_failed_sources_without_partial_insert(mock_client, data_dir, scenario, error):
    def handler(request):
        if scenario == "timeout":
            raise httpx.ReadTimeout("fixture")
        if scenario in {"missing", "wrong-extra"} and (
            scenario == "missing" or request.url.path == "/missing"
        ):
            return httpx.Response(404)
        if scenario == "unauthorized":
            return httpx.Response(403)
        if scenario == "challenge-title":
            return httpx.Response(200, html=ARTICLE.replace("Fixture Documentation", "Client Challenge"))
        if scenario == "challenge-header":
            return httpx.Response(200, html=ARTICLE, headers={"cf-mitigated": "challenge"})
        if scenario == "empty":
            return httpx.Response(200, html="<html><head><title>Title only</title></head><body></body></html>")
        if scenario == "invalid-redirect":
            return httpx.Response(302, headers={"location": "https://example.com"})
        if scenario == "big":
            return httpx.Response(200, text="not downloaded", headers={"content-length": str(9 * 1024 * 1024)})
        if scenario == "placeholder":
            pytest.fail("A placeholder reached outbound request dispatch")
        return httpx.Response(200, html=ARTICLE)

    payload = {"url": "https://example.com" if scenario == "placeholder" else DOC_URL}
    if scenario == "wrong-extra":
        payload["extraUrls"] = ["https://docs.python.org/missing"]
    with mock_client(handler) as client:
        response = client.post(f"{BASE}/projects/manual", json=payload)
        assert response.status_code == 422
        assert error in response.json()["detail"]
        assert client.get(f"{BASE}/projects").json()["total"] == 0
    assert not (data_dir / "snapshots").exists()


@pytest.mark.parametrize("oversized", [False, True])
def test_manual_gzip_stream_keeps_usable_text_and_bounds_expansion(mock_client, oversized):
    data = (b"x" * (8 * 1024 * 1024 + 1)) if oversized else ARTICLE.encode()
    compressed = gzip.compress(data)

    def handler(request):
        assert "gzip" in request.headers["accept-encoding"]
        return httpx.Response(
            200, stream=httpx.ByteStream(compressed),
            headers={"content-type": "text/html", "content-encoding": "gzip"},
        )

    with mock_client(handler) as client:
        response = client.post(f"{BASE}/projects/manual", json={"url": DOC_URL})
        if oversized:
            assert response.status_code == 422
            assert "8 MiB" in response.json()["detail"]
            assert client.get(f"{BASE}/projects").json()["total"] == 0
        else:
            assert response.status_code == 200, response.text
            assert response.json()["name"] == "Project evidence manual"
