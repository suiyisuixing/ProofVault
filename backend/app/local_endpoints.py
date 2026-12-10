import ipaddress
from urllib.parse import urlsplit

import httpx

DEFAULT_LOCAL_URL = "http://127.0.0.1:11434/v1"
DEFAULT_LOCAL_MODEL = "qwen3:8b"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
LAN_NETWORKS = tuple(ipaddress.ip_network(network) for network in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
))


def local_endpoint(value: str, *, probe: bool = False) -> str:
    url = value.strip().rstrip("/")
    message = "模型探测仅支持 127.0.0.1、localhost 或 [::1]" if probe else "本地模型须使用回环或局域网 HTTP(S) 地址"
    try:
        parts = urlsplit(url)
        if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.port == 0
                or any(symbol in url for symbol in ("@", "?", "#", "\\", "%"))
                or any(char.isspace() or ord(char) < 32 for char in url)
                or any(part in {".", ".."} for part in parts.path.split("/"))):
            raise ValueError
        if parts.hostname not in LOOPBACK_HOSTS:
            if probe or not any(ipaddress.ip_address(parts.hostname) in network for network in LAN_NETWORKS):
                raise ValueError
    except ValueError:
        raise ValueError(message) from None
    return url


class LocalTransport(httpx.HTTPTransport):
    """Resolve the special localhost name to loopback without using external DNS."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host != "localhost":
            return super().handle_request(request)
        for address in ("127.0.0.1", "::1"):
            pinned = httpx.Request(
                request.method, request.url.copy_with(host=address), headers=request.headers,
                stream=request.stream, extensions={**request.extensions, "sni_hostname": "localhost"},
            )
            try:
                return super().handle_request(pinned)
            except httpx.ConnectError:
                if address == "::1":
                    raise
        raise AssertionError("loopback connection attempt did not finish")
