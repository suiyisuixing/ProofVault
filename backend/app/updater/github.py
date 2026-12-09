import json
import re
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from time import monotonic
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx

from app.config import Settings
from app.fetching import PublicTransport, REDIRECT_STATUSES, FetchError, check_proxy_dns
from app.updater.models import UpdateError
from app.version import parse_version

API = "https://api.github.com"
AUTH_HOSTS = {"api.github.com", "github.com"}
HOSTS = AUTH_HOSTS | {"objects.githubusercontent.com", "release-assets.githubusercontent.com", "codeload.github.com"}
MAX_ASSET_BYTES = 1024**3
CHUNK = 64 * 1024
CHECKSUM_NAME = "SHA256SUMS.txt"
CHECKSUM_LINE = re.compile(r"([0-9a-fA-F]{64})[ \t]+([*]?)(.+)")


def github_host(url: str) -> str:
    try:
        parts = urlsplit(url)
        if (parts.scheme == "https" and parts.hostname in HOSTS and parts.port in (None, 443)
                and not parts.username and not parts.password and "@" not in parts.netloc
                and "#" not in url and "\\" not in url and not any(c.isspace() or ord(c) < 32 for c in url)):
            return parts.hostname
    except ValueError:
        pass
    raise UpdateError("已拦截非白名单或非 HTTPS 的 GitHub 更新地址")


def chunks(response: httpx.Response, maximum: int, deadline: float) -> Iterator[bytes]:
    encoding = response.headers.get("content-encoding", "").lower().strip()
    if encoding not in {"", "identity", "gzip"}:
        raise UpdateError("GitHub 更新响应使用了不支持的压缩格式")
    decoder = zlib.decompressobj(wbits=31) if encoding == "gzip" and not response.is_stream_consumed else None
    source = response.iter_raw(CHUNK) if decoder else response.iter_bytes(CHUNK)
    count = 0
    for piece in source:
        if monotonic() >= deadline:
            raise UpdateError("读取 GitHub 更新数据超时")
        while piece:
            try:
                part = decoder.decompress(piece, CHUNK) if decoder else piece
            except zlib.error:
                raise UpdateError("GitHub 更新响应 gzip 正文无效") from None
            piece = decoder.unconsumed_tail if decoder else b""
            count += len(part)
            if count > maximum:
                raise UpdateError("GitHub 更新响应超过大小上限")
            if part:
                yield part
    if decoder and (not decoder.eof or decoder.unused_data):
        raise UpdateError("GitHub 更新响应 gzip 正文不完整")


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    browser_url: str
    api_url: str
    size: int


@dataclass(frozen=True)
class Release:
    tag: str
    version: str
    key: tuple
    notes: str
    published_at: str
    web_url: str
    assets: dict[str, ReleaseAsset]


class Github:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self.token = settings.github_token.get_secret_value()
        self.timeout = settings.request_timeout_sec
        self.proxy = settings.outbound_proxy if transport is None else ""
        self.transport = transport

    @contextmanager
    def stream(self, url: str, *, binary: bool = False) -> Iterator[httpx.Response]:
        allow_token = True
        try:
            transport = self.transport or (None if self.proxy else PublicTransport())
            with httpx.Client(transport=transport, proxy=self.proxy or None, trust_env=False,
                              follow_redirects=False, timeout=self.timeout) as client:
                for _ in range(6):
                    host = github_host(url)
                    if self.proxy:
                        check_proxy_dns(host, 443)
                    allow_token = allow_token and host in AUTH_HOSTS
                    headers = {
                        "Accept": "application/octet-stream" if binary else "application/vnd.github+json",
                        "Accept-Encoding": "gzip, identity",
                        "User-Agent": "ProofVault-GitHub-Updater",
                        "Cookie": "",
                    }
                    if host == "api.github.com":
                        headers["X-GitHub-Api-Version"] = "2026-03-10"
                    if allow_token and self.token:
                        headers["Authorization"] = f"Bearer {self.token}"
                    with client.stream("GET", url, headers=headers) as response:
                        if response.status_code in REDIRECT_STATUSES:
                            destination = response.headers.get("location")
                            if not destination:
                                raise UpdateError("GitHub 更新资源重定向缺少目标地址")
                            url = urljoin(url, destination)
                            continue
                        if response.status_code != 200:
                            raise UpdateError(f"GitHub 更新资源返回 HTTP {response.status_code}")
                        yield response
                        return
            raise UpdateError("GitHub 更新资源重定向次数过多")
        except (httpx.TimeoutException, TimeoutError):
            raise UpdateError("连接 GitHub 更新资源超时") from None
        except (httpx.HTTPError, httpx.InvalidURL, FetchError):
            raise UpdateError("无法连接 GitHub 更新资源") from None

    def latest(self, repo: str) -> Release:
        with self.stream(f"{API}/repos/{repo}/releases/latest") as response:
            try:
                data = json.loads(b"".join(chunks(response, 2 * 1024**2, monotonic() + self.timeout)))
                if not isinstance(data, dict) or data.get("draft") or not isinstance(data.get("tag_name"), str):
                    raise ValueError
                tag = data["tag_name"]
                version, key = parse_version(tag)
                assets = data.get("assets", [])
                if not isinstance(assets, list):
                    raise ValueError
            except (ValueError, RecursionError) as exc:
                if isinstance(exc, UpdateError):
                    raise
                raise UpdateError("GitHub Release 版本或资产数据无效") from None
        names = {
            CHECKSUM_NAME, f"ProofVault-{version}-macOS-arm64.dmg", f"ProofVault-{version}-Installer.pkg",
        }
        selected = {}
        for row in assets:
            if not isinstance(row, dict) or not isinstance(row.get("name"), str) or row["name"] not in names:
                continue
            asset = release_asset(repo, tag, row)
            if asset.name in selected:
                raise UpdateError("Release 含有重名的更新资产")
            selected[asset.name] = asset
        notes, stamp = data.get("body"), data.get("published_at")
        return Release(
            tag, version, key, notes[:100_000] if isinstance(notes, str) else "",
            stamp[:40] if isinstance(stamp, str) else "",
            f"https://github.com/{repo}/releases/tag/{quote(tag, safe='')}", selected,
        )

    @contextmanager
    def asset(self, asset: ReleaseAsset) -> Iterator[httpx.Response]:
        url = asset.api_url if self.token and asset.api_url else asset.browser_url or asset.api_url
        with self.stream(url, binary=True) as response:
            yield response

    def checksum(self, manifest: ReleaseAsset, name: str) -> str:
        with self.asset(manifest) as response:
            try:
                raw = b"".join(chunks(response, 128 * 1024, monotonic() + self.timeout)).decode("utf-8-sig")
            except UnicodeError:
                raise UpdateError("SHA256SUMS.txt 格式无效") from None
        digests = []
        for line in raw.splitlines():
            match = CHECKSUM_LINE.fullmatch(line.strip())
            if match and match[3].removeprefix("./") == name:
                digests.append(match[1].lower())
        if len(digests) != 1:
            raise UpdateError("SHA256SUMS.txt 缺少唯一匹配的安装包指纹")
        return digests[0]


def release_asset(repo: str, tag: str, row: dict) -> ReleaseAsset:
    name = row["name"]
    browser, api_url = row.get("browser_download_url"), row.get("url")
    if browser:
        if not isinstance(browser, str) or github_host(browser) != "github.com":
            raise UpdateError("已拦截非预期的 GitHub Release 下载地址")
        parts = urlsplit(browser)
        prefix = f"/{repo}/releases/download/"
        path = unquote(parts.path)
        if (not path.lower().startswith(prefix.lower()) or path[len(prefix):] != f"{tag}/{name}"
                or parts.query):
            raise UpdateError("下载资产与所选仓库或 Release 不匹配")
    if api_url:
        if not isinstance(api_url, str) or github_host(api_url) != "api.github.com":
            raise UpdateError("已拦截非预期的 GitHub Release API 地址")
        path = urlsplit(api_url)
        if path.query or not re.fullmatch(rf"/repos/{re.escape(repo)}/releases/assets/[1-9][0-9]*", path.path, re.I):
            raise UpdateError("资产 API 与所选仓库不匹配")
    if not (browser or api_url):
        raise UpdateError("GitHub Release 缺少安装包下载地址")
    size = row.get("size", 0)
    if type(size) is not int or not 0 <= size <= MAX_ASSET_BYTES:
        raise UpdateError("GitHub Release 安装包大小无效或超限")
    return ReleaseAsset(name, browser or "", api_url or "", size)
