// Only the launcher can provide a ticket. A plain GET of the web UI is read-only.
const storageKey = "pv_write_session";
let token = "";

declare global {
  interface Window { __PROOFVAULT_TICKET__?: string }
}

export async function startWriteSession(): Promise<void> {
  const fragment = new URLSearchParams(window.location.hash.slice(1));
  const ticket = window.__PROOFVAULT_TICKET__ || fragment.get("pv-ticket");
  delete window.__PROOFVAULT_TICKET__;
  if (fragment.has("pv-ticket")) {
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  }
  if (!ticket) {
    token = window.sessionStorage.getItem(storageKey) || "";
    return;
  }
  token = "";
  window.sessionStorage.removeItem(storageKey);
  if (!/^[0-9a-f]{64}$/i.test(ticket)) throw new Error("无效的启动凭证");
  const response = await fetch("/api/v1/session", {
    method: "POST", headers: { "X-ProofVault-Ticket": ticket }, redirect: "error", mode: "same-origin",
    cache: "no-store"
  });
  const grant = response.ok ? await response.json() : null;
  if (typeof grant?.token !== "string" || !/^[0-9a-f]{64}$/.test(grant.token)) {
    throw new Error("无法建立写入会话");
  }
  token = grant.token;
  window.sessionStorage.setItem(storageKey, token);
}

export function sessionFetch(url: string, init?: RequestInit): Promise<Response> {
  if (!token || !init?.method || /^(GET|HEAD|OPTIONS)$/i.test(init.method)) {
    return init === undefined ? fetch(url) : fetch(url, init);
  }
  const target = new URL(url, window.location.href);
  if (target.origin !== window.location.origin || !target.pathname.startsWith("/api/v1/")) {
    throw new Error("写入请求必须发往本机同源 API");
  }
  const headers = new Headers(init.headers);
  headers.set("X-ProofVault-Session", token);
  return fetch(target.href, { ...init, headers, redirect: "error", mode: "same-origin" });
}
