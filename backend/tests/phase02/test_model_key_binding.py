import httpx
import pytest

from app.config import SettingsStore
from app.extractor.providers import request_refinement
from app.schemas import SettingsPatch


@pytest.mark.parametrize("endpoint", ["deepseekBaseUrl", "llmBaseUrl"])
@pytest.mark.parametrize("target", [
    "https://new.example.org/v1", "http://api.deepseek.com/v1", "https://api.deepseek.com:8443/v1", "",
])
def test_new_origin_clears_both_deepseek_aliases_and_preserves_other_credentials(client, data_dir, endpoint, target):
    path = "/api/v1/settings"
    initial = client.put(path, json={
        "llmApiKey": "test-first", "googleApiKey": "test-second", "githubToken": "test-third",
    })
    assert initial.status_code == 200
    response = client.put(path, json={endpoint: target})
    assert response.status_code == 200
    view = response.json()
    assert not view["hasDeepseekApiKey"] and not view["hasLlmApiKey"]
    assert view["deepseekApiKeyMasked"] == view["llmApiKeyMasked"] == ""
    assert view["deepseekBaseUrl"] == view["llmBaseUrl"] == target
    saved = SettingsStore(data_dir).read()
    assert not saved.deepseek_api_key and not saved.llm_api_key
    assert saved.google_api_key.get_secret_value() == "test-second"
    assert saved.github_token.get_secret_value() == "test-third"


def test_effective_port_and_host_normalization_and_explicit_rekey(data_dir):
    store = SettingsStore(data_dir)
    store.update(SettingsPatch(deepseek_api_key="test-first"))
    same = store.update(SettingsPatch(llm_base_url="https://API.DEEPSEEK.com:443/other", deepseek_api_key=" "))
    assert same.deepseek_api_key.get_secret_value() == "test-first"
    store.update(SettingsPatch(deepseek_base_url="https://new.example.org/v1", llm_api_key="test-replacement"))
    saved = store.read()
    assert saved.deepseek_api_key == saved.llm_api_key
    assert saved.deepseek_api_key.get_secret_value() == "test-replacement"


def test_empty_keys_do_not_opt_in_to_migrating_credentials_and_fallback_uses_its_own_key(data_dir):
    store = SettingsStore(data_dir)
    store.update(SettingsPatch(
        ai_provider_mode="google_primary", google_api_key="test-google", deepseek_api_key="test-deepseek",
        local_llm_api_key="test-local",
    ))
    store.update(SettingsPatch(
        google_base_url="https://new.example.org", google_api_key="  ",
        local_llm_base_url="http://127.0.0.1:1234/v1", local_llm_api_key=None,
    ))
    saved = store.read()
    assert not saved.local_llm_api_key and not saved.google_api_key
    sent = []

    def respond(request):
        sent.append((request.url.host, request.headers.get("authorization"), request.headers.get("x-goog-api-key")))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    assert request_refinement(saved, "test", transport=httpx.MockTransport(respond)) == {}
    assert sent == [("api.deepseek.com", "Bearer test-deepseek", None)]
