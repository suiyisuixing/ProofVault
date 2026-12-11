import httpx


def test_reading_scope_and_export_do_not_change_generation_preferences(mock_client):
    sources = {
        "https://university.edu.cn/paper": "Domestic Evidence",
        "https://university.edu/paper": "Overseas Evidence",
    }

    def publisher(request):
        title = sources[str(request.url)]
        return httpx.Response(
            200, html=f'<meta name="citation_title" content="{title}"><article><h1>{title}</h1>'
                      "<p>Methods and findings of the published paper are recorded in this source.</p></article>",
        )

    with mock_client(publisher) as client:
        for url, region in zip(sources, ("cn", "global"), strict=True):
            response = client.post("/api/v1/projects/manual", json={"url": url, "region": region, "section": "papers"})
            assert response.status_code == 200
            assert response.json()["section"] == "papers"

        assert client.get("/api/v1/settings").json()["defaultUpdateMaxItems"] == 18
        response = client.put("/api/v1/settings", json={"defaultRegionScope": "cn", "defaultUpdateMaxItems": 28})
        assert response.status_code == 200

        day = client.get("/api/v1/archives/daily").json()["items"][0]
        assert (day["projectCount"], day["cnCount"], day["globalCount"]) == (2, 1, 1)
        overseas = client.get("/api/v1/archives/daily", params={"region": "global"}).json()["items"][0]
        assert (overseas["projectCount"], overseas["cnCount"], overseas["globalCount"]) == (1, 0, 1)
        detail = client.get(f"/api/v1/archives/daily/{day['date']}", params={"section": "papers", "region": "global"}).json()
        assert [card["region"] for card in detail["articles"]] == ["global"]
        assert "Overseas Evidence" in detail["markdown"] and "Domestic Evidence" not in detail["markdown"]

        exported = client.post("/api/v1/export", json={
            "format": "markdown", "dates": [day["date"]], "region": "global", "section": "papers",
        }).json()
        assert "Overseas Evidence" in exported["content"] and "Domestic Evidence" not in exported["content"]
        current = client.get("/api/v1/settings").json()
        assert current["defaultRegionScope"] == "cn" and current["defaultUpdateMaxItems"] == 28


def test_collect_uses_default_size_and_generation_region_when_omitted(repository):
    from app.schemas import CollectJobCreate, SettingsPatch

    repository.settings.update(SettingsPatch(defaultRegionScope="cn", defaultUpdateMaxItems=28))
    default_job = repository.start_job(CollectJobCreate(mode="radar"))
    default_request = repository.job_request(default_job.job_id)
    assert (default_request.region, default_request.max_items) == ("cn", 28)

    explicit_job = repository.start_job(CollectJobCreate(mode="topic", region="global", max_items=10))
    explicit_request = repository.job_request(explicit_job.job_id)
    assert (explicit_request.region, explicit_request.max_items) == ("global", 10)
