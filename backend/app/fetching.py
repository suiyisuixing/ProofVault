import ipaddress
import socket
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import Message
from time import monotonic
from typing import TypeAlias
from urllib.parse import SplitResult, urljoin

import httpx

from app.config import Settings
from app.version import DEFAULT_VERSION
from app.provenance_gate import HOST_LABEL, LOCAL_SUFFIXES, ProvenanceError, iso_utc, validate_source_url

MAX_BYTES = 8 * 1024 * 1024
MAX_OFFICIAL_ATTACHMENT_BYTES = 20 * 1024 * 1024
BINARY_ATTACHMENT_TYPES = {
    "application/pdf", "application/octet-stream",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
USER_AGENT = f"ProofVault/{DEFAULT_VERSION} (public evidence archive)"
FAKE_IP_BLOCK = ipaddress.ip_network("198.18.0.0/15")
NON_PUBLIC_SUFFIXES = LOCAL_SUFFIXES + (
    ".localdomain", ".internal", ".intranet", ".lan", ".home", ".home.arpa", ".corp", ".onion",
)
# Response policy needed when a public browser request is fulfilled through the pinned fetcher.
RENDER_POLICY_HEADERS = {
    "access-control-allow-credentials", "access-control-allow-origin", "access-control-expose-headers",
    "content-security-policy", "cross-origin-opener-policy", "cross-origin-resource-policy",
    "permissions-policy", "referrer-policy", "x-content-type-options", "x-frame-options",
}


class FetchError(ValueError):
    """A public URL could not be fetched as usable evidence."""

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def is_public_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return address.is_global and not address.is_multicast and not address.is_reserved


def _validate_fetch_host(host: str) -> None:
    try:
        literal = ipaddress.ip_address(host.removesuffix("."))
    except ValueError:
        try:
            host = host.encode("idna").decode("ascii").lower().removesuffix(".")
        except UnicodeError:
            raise FetchError("来源域名无效") from None
        labels = host.split(".")
        if (len(labels) < 2 or labels[-1].isdigit() or host.endswith(NON_PUBLIC_SUFFIXES)
                or not all(HOST_LABEL.fullmatch(label) for label in labels)):
            raise FetchError("来源必须指向公网域名")
        # Reject non-canonical numeric addresses accepted by some network stacks.
        try:
            socket.inet_aton(host)
        except OSError:
            return
        raise FetchError("来源须使用规范的 IP 地址")
    if not is_public_address(literal):
        raise FetchError("来源必须指向公网地址")


def validate_fetch_target(url: str) -> SplitResult:
    try:
        parts = validate_source_url(url)
    except ProvenanceError as error:
        raise FetchError(str(error)) from None
    _validate_fetch_host(parts.hostname)
    return parts


def check_proxy_dns(host: str, port: int) -> None:
    # This helper is also called directly by the updater. Check names before
    # allowing a proxy to resolve a public domain unavailable to local DNS.
    _validate_fetch_host(host)
    try:
        answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return  # The explicitly configured proxy can resolve public names remotely.
    for answer in answers:
        addr = ipaddress.ip_address(answer[4][0])
        if not is_public_address(addr) and addr not in FAKE_IP_BLOCK:
            raise FetchError("代理目标解析到内网或保留地址")


class PublicTransport(httpx.HTTPTransport):
    def __init__(self) -> None:
        super().__init__(trust_env=False, limits=httpx.Limits(max_keepalive_connections=0))

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.raw_host.decode("ascii")
        port = request.url.port or (443 if request.url.scheme == "https" else 80)
        try:
            answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            raise FetchError("无法解析来源域名") from None
        addresses = list(dict.fromkeys(ipaddress.ip_address(item[4][0]) for item in answers))
        if not addresses or any(not is_public_address(ip) for ip in addresses):
            raise FetchError("来源必须指向公网地址")

        # Pin the validated address for the connection while retaining Host and TLS hostname.
        addresses.sort(key=lambda address: address.version)
        deadline = monotonic() + request.extensions.get("timeout", {}).get("connect", 20)
        limit = min(len(addresses), 3)
        for index, address in enumerate(addresses[:limit]):
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            timeouts = request.extensions.get("timeout", {}).copy()
            timeouts["connect"] = remaining / (limit - index)
            pinned = httpx.Request(
                request.method,
                request.url.copy_with(host=str(address)),
                headers=request.headers,
                stream=request.stream,
                extensions={**request.extensions, "timeout": timeouts, "sni_hostname": host},
            )
            try:
                return super().handle_request(pinned)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                continue
        raise FetchError("无法连接来源站点")


@dataclass(frozen=True)
class FetchedDocument:
    url: str
    body: bytes
    content_type: str
    encoding: str | None
    http_code: int
    reason: str
    fetched_at: str
    response_headers: tuple[tuple[str, str], ...] = ()


FetchObserver: TypeAlias = Callable[[str, FetchedDocument | None, FetchError | None, int], None]


class PublicFetcher:
    def __init__(
        self, client: httpx.Client, timeout: float, *, check_proxy_targets: bool | None = None,
        outbound_proxy: str = "",
        deadline: float = float("inf"), observer: FetchObserver | None = None,
    ):
        self.client = client
        self.timeout = timeout
        self.outbound_proxy = outbound_proxy
        self.check_proxy_targets = bool(outbound_proxy) if check_proxy_targets is None else check_proxy_targets
        self.deadline = deadline
        self.observer = observer
        self.connect_timeout = timeout
        self.read_timeout = timeout
        self.attachment_host = ""
        self.url_scope: Callable[[str], bool] | None = None

    def scoped(self, allow: Callable[[str], bool]) -> "PublicFetcher":
        """Apply a connector's source boundary to the initial URL and every redirect."""
        fetcher = copy(self)
        previous = self.url_scope
        fetcher.url_scope = allow if previous is None else lambda url: previous(url) and allow(url)
        return fetcher

    def limited(self, seconds: float) -> "PublicFetcher":
        fetcher = copy(self)
        fetcher.deadline = min(self.deadline, monotonic() + seconds)
        return fetcher

    def with_official_attachment_limit(self, *, host: str) -> "PublicFetcher":
        """Permit a larger binary body from the already identified organizer host."""
        fetcher = copy(self)
        fetcher.attachment_host = host.lower().rstrip(".")
        return fetcher

    def fast_requests(self, *, connect: float, read: float) -> "PublicFetcher":
        fetcher = copy(self)
        fetcher.connect_timeout = min(self.connect_timeout, connect)
        fetcher.read_timeout = min(self.read_timeout, read)
        fetcher.timeout = min(self.timeout, read)
        return fetcher

    def observed(self, observer: FetchObserver) -> "PublicFetcher":
        fetcher = copy(self)
        fetcher.observer = observer
        return fetcher

    def get(
        self, url: str, *, github_token: str = "", api: bool = False, accept: str | None = None
    ) -> FetchedDocument:
        started = monotonic()
        try:
            document = self._get(url, github_token=github_token, api=api, accept=accept)
        except FetchError as error:
            if self.observer:
                self.observer(url, None, error, round((monotonic() - started) * 1000))
            raise
        if self.observer:
            self.observer(url, document, None, round((monotonic() - started) * 1000))
        return document

    def _get(
        self, url: str, *, github_token: str, api: bool, accept: str | None,
    ) -> FetchedDocument:
        deadline = min(self.deadline, monotonic() + self.timeout)
        observed_status: int | None = None
        try:
            for _ in range(6):
                hop_started = monotonic()
                parts = validate_fetch_target(url)
                if self.url_scope is not None and not self.url_scope(url):
                    raise FetchError("来源跳转不在公开采集范围内")
                if deadline <= monotonic():
                    raise FetchError("抓取来源超时")
                if self.check_proxy_targets:
                    check_proxy_dns(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
                timeout = deadline - monotonic()
                if timeout <= 0:
                    raise FetchError("抓取来源超时")
                headers = {
                    "Accept": accept or ("application/json" if api else "*/*"),
                    "Accept-Encoding": "gzip, identity",
                    "User-Agent": USER_AGENT,
                    "Cookie": "",
                }
                if (
                    api and parts.scheme == "https" and parts.hostname == "api.github.com"
                    and parts.port in {None, 443}
                    and (parts.path.startswith("/repos/") or parts.path == "/search/repositories")
                ):
                    headers["Accept"] = accept or "application/vnd.github+json"
                    headers["X-GitHub-Api-Version"] = "2026-03-10"
                    if github_token:
                        headers["Authorization"] = f"Bearer {github_token}"
                limits = httpx.Timeout(timeout, connect=min(timeout, self.connect_timeout),
                                       read=min(timeout, self.read_timeout))
                with self.client.stream("GET", url, headers=headers, timeout=limits) as response:
                    if response.status_code in REDIRECT_STATUSES:
                        location = response.headers.get("location")
                        if not location:
                            raise FetchError("来源重定向缺少目标地址", status_code=response.status_code)
                        if self.observer:
                            redirect = FetchedDocument(url, b"", "", None, response.status_code,
                                                       "重定向", iso_utc(datetime.now(UTC)))
                            self.observer(url, redirect, None, round((monotonic() - hop_started) * 1000))
                        url = urljoin(url, location)
                        if parts.fragment and "#" not in location:
                            url += "#" + parts.fragment
                        continue
                    observed_status = response.status_code
                    if response.status_code != 200:
                        raise FetchError(f"来源返回 HTTP {response.status_code}", status_code=response.status_code)
                    if response.headers.get("cf-mitigated", "").lower() == "challenge":
                        raise FetchError("来源返回访问验证页，缺少可核验正文")
                    content = Message()
                    content["Content-Type"] = response.headers.get("Content-Type", "application/octet-stream")
                    body_limit = MAX_BYTES
                    if (
                        parts.hostname.lower().rstrip(".") == self.attachment_host
                        and content.get_content_type() in BINARY_ATTACHMENT_TYPES
                    ):
                        body_limit = MAX_OFFICIAL_ATTACHMENT_BYTES
                    body = self._read_body(response, deadline, body_limit)
                    return FetchedDocument(
                        url=url,
                        body=body,
                        content_type=content.get_content_type(),
                        encoding=content.get_content_charset(),
                        http_code=response.status_code,
                        reason=response.reason_phrase or "OK",
                        fetched_at=iso_utc(datetime.now(UTC)),
                        response_headers=tuple((name, value) for name, value in response.headers.items()
                                               if name in RENDER_POLICY_HEADERS or name in {"link", "x-next-page"}),
                    )
        except ProvenanceError as error:
            raise FetchError(str(error)) from None
        except httpx.TimeoutException:
            raise FetchError("抓取来源超时", status_code=observed_status) from None
        except FetchError as error:
            if error.status_code is None and observed_status is not None:
                raise FetchError(str(error), status_code=observed_status) from None
            raise
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            raise FetchError("来源无法访问或响应格式无效", status_code=observed_status) from None
        raise FetchError("来源重定向次数过多")

    @staticmethod
    def _read_body(response: httpx.Response, deadline: float, max_bytes: int = MAX_BYTES) -> bytes:
        content_encoding = response.headers.get("content-encoding", "identity").lower().strip()
        if content_encoding not in {"", "identity", "gzip"}:
            raise FetchError("来源响应使用了不支持的压缩格式")
        length = response.headers.get("content-length")
        if length and length.isdigit() and int(length) > max_bytes:
            raise FetchError(f"来源响应超过 {max_bytes // (1024 * 1024)} MiB")
        decoder = zlib.decompressobj(wbits=31) if content_encoding == "gzip" else None
        chunks = response.iter_raw(chunk_size=32 * 1024) if decoder else response.iter_bytes()
        body = bytearray()
        for chunk in chunks:
            if monotonic() >= deadline:
                raise FetchError("读取来源正文超时")
            if decoder:
                try:
                    chunk = decoder.decompress(chunk, max_bytes - len(body) + 1)
                except zlib.error:
                    raise FetchError("来源 gzip 正文无法解压") from None
            if len(body) + len(chunk) > max_bytes:
                raise FetchError(f"来源响应超过 {max_bytes // (1024 * 1024)} MiB")
            body.extend(chunk)
        if decoder and (not decoder.eof or decoder.unused_data):
            raise FetchError("来源 gzip 正文不完整或格式无效")
        return bytes(body)


@contextmanager
def open_fetcher(settings: Settings, transport: httpx.BaseTransport | None = None) -> Iterator[PublicFetcher]:
    proxy = settings.outbound_proxy if transport is None else ""
    if transport is None and not proxy:
        transport = PublicTransport()
    with httpx.Client(
        transport=transport, proxy=proxy or None, follow_redirects=False, trust_env=False
    ) as client:
        # An injected transport replaces this HTTP client only. A renderer
        # process creates its own client and still needs the configured proxy.
        yield PublicFetcher(client, settings.request_timeout_sec, check_proxy_targets=bool(proxy),
                            outbound_proxy=settings.outbound_proxy)
