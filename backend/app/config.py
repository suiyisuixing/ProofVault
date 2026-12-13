import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic.alias_generators import to_camel

from app.filesystem import exclusive_file_lock, open_regular_file, protect_private_file, write_json_atomically
from app.local_endpoints import DEFAULT_LOCAL_MODEL, DEFAULT_LOCAL_URL
from app.research_feed_config import DEFAULT_RESEARCH_FEED_URLS
from app.schemas import AiProviderMode, AutoRefreshMinutes, GenerationOptions, NetworkTimeout, SettingsPatch, SettingsView
from app.updater.repo import DEFAULT_GITHUB_UPDATE_REPO, normalize_update_repo

LEGACY_FIELDS = tuple((f"llm_{suffix}", f"deepseek_{suffix}") for suffix in ("base_url", "model", "api_key"))
SECRET_FIELDS = ("github_token", "llm_api_key", "deepseek_api_key", "google_api_key", "local_llm_api_key")


def get_data_dir() -> Path:
    override = os.environ.get("PROOFVAULT_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    legacy = Path.home() / ".proofvault"
    if os.name == "nt" and not legacy.exists():
        profile = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return (profile / "ProofVault").resolve()
    return legacy.resolve()


def validate_http_endpoint(value: str, *, proxy: bool = False) -> str:
    url = value if proxy else value.strip()
    if not url:
        return url
    try:
        parts = urlsplit(url)
        parsed = httpx.URL(url)
        if (
            parts.scheme not in {"http", "https"}
            or not parsed.host
            or "@" in parts.netloc
            or parts.port == 0
            or any(char.isspace() or ord(char) < 32 for char in url)
            or "\\" in url
            or "?" in url or "#" in url
            or (proxy and parts.path not in {"", "/"})
        ):
            raise ValueError
    except (ValueError, httpx.InvalidURL):
        raise ValueError("须填写不含账密的 HTTP(S) 地址") from None
    return url


def _model_origin(value: str) -> tuple[str, bytes, int | None]:
    # Use the provider client's host normalization and default port handling.
    url = httpx.URL(value)
    return url.scheme, url.raw_host, url.port


def synchronize_legacy_fields(changes: dict) -> dict:
    synchronized = changes.copy()
    for legacy, provider in LEGACY_FIELDS:
        values = (synchronized.pop(provider, None), synchronized.pop(to_camel(provider), None),
                  synchronized.pop(legacy, None), synchronized.pop(to_camel(legacy), None))
        value = next((item for item in values if item is not None), None)
        if value is not None:
            synchronized[provider] = synchronized[legacy] = value
    return synchronized


class Settings(GenerationOptions):
    github_token: SecretStr = Field(default_factory=lambda: SecretStr(""))
    ai_provider_mode: AiProviderMode = "deepseek_primary"
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    deepseek_model: str = "deepseek-chat"
    google_base_url: str = "https://generativelanguage.googleapis.com"
    google_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    google_model: str = "gemini-2.5-flash"
    outbound_proxy: str = ""
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))
    llm_model: str = "deepseek-chat"
    enable_cn_sources: bool = True
    enable_global_sources: bool = True
    request_timeout_sec: NetworkTimeout = 20
    github_leaderboard_auto_minutes: AutoRefreshMinutes = 0
    github_update_repo: str = DEFAULT_GITHUB_UPDATE_REPO
    auto_update_check: bool = False
    auto_update_download: bool = False
    local_llm_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""))

    @field_validator("github_update_repo")
    @classmethod
    def update_repo(cls, value: str) -> str:
        return normalize_update_repo(value)

    @model_validator(mode="before")
    @classmethod
    def read_legacy(cls, data):
        return synchronize_legacy_fields(data) if isinstance(data, dict) else data

    @field_validator("outbound_proxy")
    @classmethod
    def validate_proxy(cls, value: str) -> str:
        return validate_http_endpoint(value, proxy=True)

    @field_validator("llm_base_url", "deepseek_base_url", "google_base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        return validate_http_endpoint(value)

    @field_validator("llm_model", "deepseek_model", "google_model")
    @classmethod
    def normalize_model(cls, value: str) -> str:
        return value.strip()

    @property
    def llm_configured(self) -> bool:
        if self.ai_provider_mode == "local_only":
            return self.local_configured
        return self.ai_provider_mode != "rules_only" and bool(
            (self.deepseek_api_key and self.deepseek_base_url and self.deepseek_model)
            or (self.google_api_key and self.google_base_url and self.google_model)
            or (self.ai_provider_mode.endswith("_primary") and self.local_configured)
        )

    @property
    def local_configured(self) -> bool:
        return bool(self.local_llm_base_url and self.local_llm_model and (
            self.ai_provider_mode.startswith("local_") or self.local_llm_api_key
            or self.local_llm_base_url != DEFAULT_LOCAL_URL or self.local_llm_model != DEFAULT_LOCAL_MODEL
        ))

    def public_view(self) -> SettingsView:
        return SettingsView(
            **self.model_dump(include=set(GenerationOptions.model_fields)),
            research_feed_defaults=list(DEFAULT_RESEARCH_FEED_URLS),
            github_token_masked=mask_secret(self.github_token),
            has_github_token=bool(self.github_token),
            ai_provider_mode=self.ai_provider_mode,
            deepseek_base_url=self.deepseek_base_url,
            deepseek_model=self.deepseek_model,
            has_deepseek_api_key=bool(self.deepseek_api_key),
            deepseek_api_key_masked=mask_secret(self.deepseek_api_key),
            google_base_url=self.google_base_url,
            google_model=self.google_model,
            has_google_api_key=bool(self.google_api_key),
            google_api_key_masked=mask_secret(self.google_api_key),
            outbound_proxy=self.outbound_proxy,
            llm_base_url=self.llm_base_url,
            llm_model=self.llm_model,
            has_llm_api_key=bool(self.llm_api_key),
            llm_api_key_masked=mask_secret(self.llm_api_key),
            enable_cn_sources=self.enable_cn_sources,
            enable_global_sources=self.enable_global_sources,
            request_timeout_sec=self.request_timeout_sec,
            github_leaderboard_auto_minutes=self.github_leaderboard_auto_minutes,
            github_update_repo=self.github_update_repo,
            auto_update_check=self.auto_update_check,
            auto_update_download=self.auto_update_download,
            local_llm_api_key_masked=mask_secret(self.local_llm_api_key),
            has_local_llm_api_key=bool(self.local_llm_api_key),
        )


def mask_secret(secret: SecretStr) -> str:
    value = secret.get_secret_value()
    if not value:
        return ""
    prefixes = ("github_pat_", "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "sk-", "AIza")
    prefix = next((item for item in prefixes if value.startswith(item)), "")
    suffix = value[-4:] if len(value) >= len(prefix) + 8 else ""
    masked = f"{prefix}****{suffix}"
    return masked if masked != value else "••••"


class SettingsError(ValueError):
    pass


class SettingsStore:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "settings.json"
        self.lock_path = data_dir / ".settings.lock"

    def read(self) -> Settings:
        try:
            fd = open_regular_file(self.path, os.O_RDONLY)
        except FileNotFoundError:
            return Settings()
        with os.fdopen(fd, encoding="utf-8") as stream:
            protect_private_file(stream.fileno())
            try:
                return Settings.model_validate_json(stream.read())
            except ValidationError:
                raise RuntimeError("本地设置文件格式无效") from None

    def update(self, patch: SettingsPatch) -> Settings:
        changes = patch.model_dump(exclude_unset=True, exclude_none=True)
        if "research_feed_urls" in patch.model_fields_set:
            changes["research_feed_urls"] = patch.research_feed_urls
        for field in SECRET_FIELDS:
            if not changes.get(field):
                changes.pop(field, None)
            else:
                changes[field] = SecretStr(changes[field])
        changes = synchronize_legacy_fields(changes)

        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with exclusive_file_lock(self.lock_path):
            current = self.read()
            try:
                updated = Settings.model_validate(current.model_dump() | changes)
            except ValidationError as error:
                fields = "、".join(to_camel(str(item["loc"][0])) for item in error.errors())
                raise SettingsError(f"设置地址或参数无效（{fields}）") from None
            # Compare with the locked record. Both DeepSeek aliases were synchronized above.
            for provider in ("deepseek", "llm", "google", "local_llm"):
                endpoint, key = f"{provider}_base_url", f"{provider}_api_key"
                if endpoint not in changes or key in changes or not getattr(current, key):
                    continue
                if _model_origin(getattr(current, endpoint)) != _model_origin(getattr(updated, endpoint)):
                    setattr(updated, key, SecretStr(""))
            payload = updated.model_dump(mode="json", by_alias=True)
            for field in SECRET_FIELDS:
                payload[to_camel(field)] = getattr(updated, field).get_secret_value()
            write_json_atomically(self.path, payload)
            return updated
