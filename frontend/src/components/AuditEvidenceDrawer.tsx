import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { anchorLabel, publicResearchLink } from "../researchReading";
import { fetchRawSnapshot, fetchSnapshotPreview, saveResearchSnapshot } from "../services/apiClient";
import type { ClaimDecision, ClaimVerdict, WorkspaceChange } from "../types/workspace";
import { IconClose, IconExternal, IconShield } from "./Icons";
import "./auditEvidenceDrawer.css";

export interface AuditEvidence {
  url: string;
  label: string;
  kind?: string;
  sha256?: string;
  mimeType?: string;
  fetchedAt?: string;
  httpStatus?: number;
  anchor?: string;
  quote?: string;
  allowLatest?: boolean;
  origin?: "public_source" | "user" | "model" | "manual" | "legacy";
}

export interface AuditClaim {
  id: string;
  label: string;
  value: string | number | boolean | null;
  detail?: string;
  evidence?: readonly (string | AuditEvidence)[];
  status?: "verified" | "review";
  verdict?: ClaimVerdict;
  decidedAt?: string;
  origin?: AuditEvidence["origin"];
  quote?: string;
  anchor?: string;
}

export const claimLabels: Record<ClaimVerdict, string> = {
  match: "匹配",
  conflict: "冲突",
  insufficient: "证据不足",
  unchecked: "未检查",
  failed: "采集失败",
};

const originLabels = {
  public_source: "公开来源",
  user: "用户输入",
  model: "模型概括",
  manual: "人工备注",
  legacy: "旧版记录",
};

export function auditDecision(id: string, claim: ClaimDecision, label: string, value?: AuditClaim["value"]): AuditClaim {
  const evidence = claim.evidence ?? [];
  const raw = evidence.find(source => source.quote);
  return {
    id, label, value: value ?? claim.value ?? null, detail: claim.reason,
    verdict: claim.verdict, decidedAt: claim.decidedAt,
    origin: claim.input?.origin ?? (evidence.length ? "public_source" : undefined),
    quote: claim.input?.quote ?? raw?.quote,
    anchor: claim.input?.anchor ?? raw?.anchor,
    evidence,
  };
}

type AuditTab = "claims" | "sources" | "snapshot" | "diff";

export interface AuditDrawerRequest {
  title: string;
  evidence?: readonly AuditEvidence[];
  claims?: readonly AuditClaim[];
  focusEvidence?: string;
  focusClaim?: string;
  change?: WorkspaceChange;
  initialTab?: AuditTab;
}

const digestPattern = /^[a-f0-9]{64}$/i;
const tabs: ReadonlyArray<[AuditTab, string]> = [
  ["claims", "声明对账"], ["sources", "采集凭证"], ["snapshot", "本地快照"], ["diff", "跨期对比"],
];
const sourceNames: Record<string, string> = {
  notice: "公开公告", attachment: "附件", feed: "订阅原文", rendered: "动态网页", repository: "公开仓库",
  demo: "演示来源", paper: "论文原文", article: "公开文章", project: "赛事项目页", readme: "README",
  commit: "提交记录", language: "语言统计", release: "发布记录", api: "采集接口",
};

function auditableInstant(reference?: string): string {
  if (!reference || !/\d{2}:\d{2}/.test(reference)) return reference || "时间未记录";
  const date = new Date(reference);
  return Number.isNaN(date.getTime()) ? reference : date.toISOString().replace(/\.\d+Z$/, "Z").replace("T", " ");
}

function formatValue(value: unknown): string {
  if (value === true) return "是";
  if (value === false) return "否";
  if (value == null || value === "") return "待核验";
  if (typeof value === "number") return value.toLocaleString("zh-CN");
  return typeof value === "string" ? value : JSON.stringify(value);
}

function matchesSource(source: AuditEvidence, key: string): boolean {
  return Boolean(key && (source.url === key || source.sha256?.toLowerCase() === key.toLowerCase()));
}

function citationIndex(sources: readonly AuditEvidence[], ref: string | AuditEvidence): number {
  if (typeof ref === "string") return sources.findIndex(source => matchesSource(source, ref));
  // A digest proves content, but only the URL and anchor identify the cited row.
  const sameDocument = (source: AuditEvidence) =>
    source.url === ref.url && source.sha256?.toLowerCase() === ref.sha256?.toLowerCase();
  const exact = sources.findIndex(source => sameDocument(source) && (source.anchor || "") === (ref.anchor || ""));
  if (exact >= 0 || !ref.anchor?.startsWith("JSON ")) return exact;
  return sources.findIndex(source => sameDocument(source) && !source.anchor);
}

function endpointSource(source: AuditEvidence): boolean {
  if (source.kind === "api") return true;
  try {
    const url = new URL(source.url);
    return url.hostname.startsWith("api.") || /^\/api\//.test(url.pathname);
  } catch {
    return false;
  }
}

export async function readAuditSnapshot(source: AuditEvidence, signal?: AbortSignal, offset = 0) {
  if (source.sha256 && digestPattern.test(source.sha256)) {
    try {
      const preview = await fetchSnapshotPreview(source.sha256, { mimeType: source.mimeType, signal, offset });
      return { ...preview, match: "exact" as const };
    } catch (error) {
      if (!source.allowLatest || !source.url || signal?.aborted) throw error;
    }
  }
  if (!source.allowLatest || !source.url) throw new Error("这份凭证没有可读取的本地快照。");
  const confirmed = source.sha256 && digestPattern.test(source.sha256) ? source.sha256.toLowerCase() : undefined;
  const raw = await fetchRawSnapshot(source.url, confirmed, signal);
  return { text: raw.latestText, sha256: raw.snapshotSha256 ?? "", nextOffset: null, kind: "text",
    match: raw.snapshotMatch === "exact" ? "exact" as const : "latest" as const };
}

type ArchivedSnapshot = Awaited<ReturnType<typeof readAuditSnapshot>>;

async function copyDigest(value: string) {
  if (navigator.clipboard) {
    try {
      await navigator.clipboard.writeText(value);
      return;
    } catch {
      // Safari can restrict the Clipboard API for embedded local documents.
    }
  }
  const field = document.createElement("textarea");
  field.value = value;
  field.readOnly = true;
  field.className = "pv-audit-copy-field";
  (document.querySelector(".pv-audit-drawer[open]") ?? document.body).appendChild(field);
  const active = document.activeElement;
  try {
    field.select();
    if (!document.execCommand("copy")) throw new Error("Clipboard access unavailable");
  } finally {
    field.remove();
    if (active instanceof HTMLElement) active.focus();
  }
}

function SourceActions({ source, onRead }: { source: AuditEvidence; onRead?: () => void }) {
  const [feedback, setFeedback] = useState("");
  const [saving, setSaving] = useState(false);
  const digest = source.sha256 && digestPattern.test(source.sha256) ? source.sha256 : undefined;

  return <div className="pv-audit-actions">
    {onRead && (digest || source.allowLatest) && <button type="button" className="pv-audit-read" onClick={onRead}>查看本地快照</button>}
    {digest && <>
      <code title="SHA-256 短指纹">{digest.slice(0, 12)}…</code>
      <button type="button" onClick={() => void copyDigest(digest).then(
        () => setFeedback("已复制完整 SHA-256"),
        () => setFeedback(digest),
      )}>复制 SHA-256</button>
    </>}
    {digest && !source.allowLatest && <button type="button" disabled={saving} onClick={async () => {
      setSaving(true);
      setFeedback("");
      try {
        await saveResearchSnapshot({ sha256: digest.toLowerCase(), mimeType: source.mimeType ?? "", kind: source.kind ?? "" });
      } catch (error) {
        setFeedback(error instanceof Error ? error.message : "原始快照保存失败。");
      } finally {
        setSaving(false);
      }
    }}>{saving ? "正在保存…" : "保存原始快照"}</button>}
    {feedback && <span role="status" className="break-all">{feedback}</span>}
  </div>;
}

function ClaimsPanel({ claims, sources, focus, onSource }: {
  claims: readonly AuditClaim[]; sources: readonly AuditEvidence[]; focus?: string; onSource: (index: number) => void;
}) {
  if (!claims.length) return <p className="pv-audit-empty">当前项目暂无单独记录的指标声明。可在「采集凭证」回查来源。</p>;
  return <table className="pv-audit-claims">
    <thead><tr><th scope="col">声明与核验结果</th><th scope="col">对应原文</th></tr></thead>
    <tbody>{claims.map(claim => {
      const matches = (claim.evidence ?? []).map(ref => citationIndex(sources, ref)).filter(index => index >= 0);
      const label = claim.verdict ? claimLabels[claim.verdict]
        : claim.status === "verified" ? "匹配" : claim.status === "review" ? "证据不足" : "旧版待复核";
      const verified = claim.verdict ? claim.verdict === "match" : claim.status === "verified";
      return <tr key={claim.id} data-audit-focus={focus === claim.id || undefined} tabIndex={-1}>
        <td><p className="pv-audit-label">{claim.label}</p>
          <p className="pv-audit-claim-value">{formatValue(claim.value)}</p>
          {claim.detail && <p className="pv-audit-muted">{claim.detail}</p>}
          <span className={verified ? "pv-audit-tag pv-audit-verified" : "pv-audit-tag pv-audit-review"}>{label}</span>
          {claim.origin && <p className="pv-audit-muted">{originLabels[claim.origin]}</p>}
          {claim.decidedAt && <p className="pv-audit-muted">判定时间 {auditableInstant(claim.decidedAt)}</p>}
        </td>
        <td>{claim.quote && <blockquote><mark>{claim.quote}</mark></blockquote>}
        {claim.anchor && <p className="pv-audit-muted">原文位置 {anchorLabel(claim.anchor)}</p>}
        {[...new Set(matches)].map(index => <div key={index} className="pv-audit-quote-link">
          {!claim.quote && (sources[index].quote ? <blockquote><mark>{sources[index].quote}</mark></blockquote>
            : <p className="pv-audit-muted">本条未单独摘录，原文见凭证快照。</p>)}
          <button type="button" className="pv-audit-text-button" onClick={() => onSource(index)}>
            查看凭证 · {sources[index].label || `来源 ${index + 1}`}
          </button>
        </div>)}
        {!matches.length && <p className="pv-audit-muted">暂无指向该声明的冻结快照</p>}</td>
      </tr>;
    })}</tbody>
  </table>;
}

function SourcesPanel({ sources, selected, onRead }: {
  sources: readonly AuditEvidence[]; selected: number; onRead: (index: number) => void;
}) {
  if (!sources.length) return <p className="pv-audit-empty">当前项目暂无已记录的采集凭证。</p>;
  return <ol className="pv-audit-sources">
    {sources.map((source, index) => {
      const url = publicResearchLink(source.url);
      return <li className="pv-audit-card" key={index} data-audit-focus={selected === index || undefined} tabIndex={-1}>
        <div className="pv-audit-source-title">
          <h3>{source.label || `来源 ${index + 1}`}</h3>
          <span className="pv-audit-tag">{source.origin ? originLabels[source.origin] : endpointSource(source) ? "采集接口" : sourceNames[source.kind ?? ""] ?? "原始来源"}</span>
        </div>
        {source.quote && <blockquote><mark>{source.quote}</mark></blockquote>}
        <dl className="pv-audit-metadata">
          {source.anchor && <div><dt>原文位置</dt><dd>{anchorLabel(source.anchor)}</dd></div>}
          {url && <div><dt>{endpointSource(source) ? "API 端点" : "来源地址"}</dt>
            <dd><a href={url} target="_blank" rel="noopener noreferrer">{source.url}<IconExternal /></a></dd>
          </div>}
          {source.fetchedAt && <div><dt>采集时间</dt><dd>{auditableInstant(source.fetchedAt)}</dd></div>}
          {source.httpStatus !== undefined && source.httpStatus > 0 && <div><dt>采集状态</dt><dd>HTTP {source.httpStatus}</dd></div>}
        </dl>
        <SourceActions key={source.sha256 ?? source.url} source={source} onRead={() => onRead(index)} />
      </li>;
    })}
  </ol>;
}

function SnapshotReader({ sources, selected, onSelect }: {
  sources: readonly AuditEvidence[]; selected: number; onSelect: (index: number) => void;
}) {
  const [snapshot, setSnapshot] = useState<ArchivedSnapshot | null>(null);
  const [error, setError] = useState("");
  const [loadingMore, setLoadingMore] = useState(false);
  const request = useRef<AbortController | null>(null);
  const source = sources[selected];

  useEffect(() => {
    const abort = new AbortController();
    request.current = abort;
    setSnapshot(null);
    setError("");
    setLoadingMore(false);
    if (source) readAuditSnapshot(source, abort.signal).then(
      value => { if (!abort.signal.aborted) setSnapshot(value); },
      failure => { if (!abort.signal.aborted) setError(failure.message || "无法读取本地快照。"); },
    );
    return () => abort.abort();
  }, [source]);

  const next = snapshot?.nextOffset;
  async function loadMore() {
    if (next == null || !source || !request.current) return;
    const signal = request.current.signal;
    setLoadingMore(true);
    try {
      const result = await readAuditSnapshot(source, signal, next);
      if (!signal.aborted) setSnapshot(old => old ? { ...result, text: old.text + result.text } : result);
    } catch (failure) {
      if (!signal.aborted) setError(failure instanceof Error ? failure.message : "无法读取后续快照文本。");
    } finally {
      if (!signal.aborted) setLoadingMore(false);
    }
  }

  const readable = sources.map((proof, index) => ({ proof, index })).filter(({ proof }) =>
    (proof.sha256 && digestPattern.test(proof.sha256)) || proof.allowLatest);
  return <section className="pv-audit-reader" aria-label="本地快照阅读器">
    {readable.length > 0 && <label className="pv-audit-select">
      <span>选择证据</span>
      <select value={source ? selected : ""} onChange={event => onSelect(Number(event.target.value))}>
        {(!source || !readable.some(row => row.index === selected)) && <option value="">选择一份本地快照</option>}
        {readable.map(({ proof, index }) => <option key={index} value={index}>{proof.label || `来源 ${index + 1}`}</option>)}
      </select>
    </label>}
    {source && <div className="pv-audit-card">
      <div className="pv-audit-source-title">
        <h3>{source.label || "本地快照"}</h3>
        <span className="pv-audit-tag">{snapshot?.match === "exact" ? "已匹配原始指纹" : "本机文件"}</span>
      </div>
      {source.anchor && <p className="pv-audit-muted">{anchorLabel(source.anchor)}</p>}
      {snapshot?.match === "latest" && <p className="pv-audit-muted">历史来源只记录了网址，此处展示最新留存版本。</p>}
      <SourceActions key={source.sha256 ?? source.url} source={snapshot?.sha256 ? { ...source, sha256: snapshot.sha256 } : source} />
    </div>}
    {error && <p role="alert" className="pv-audit-empty">{error}</p>}
    {source && !snapshot && !error && <p role="status" className="pv-audit-empty">正在从本机读取快照…</p>}
    {!source && <p className="pv-audit-empty">当前项目没有可读取的本地快照。</p>}
    {snapshot && (snapshot.text
      ? <pre className="pv-audit-document" data-testid="audit-snapshot-text" tabIndex={0}>{snapshot.text}</pre>
      : <p className="pv-audit-empty">该文件没有可提取的文本。可保存原始快照进行查阅。</p>)}
    {next != null && <button type="button" className="pv-audit-text-button" disabled={loadingMore} onClick={() => void loadMore()}>
      {loadingMore ? "读取中…" : "继续读取快照正文"}
    </button>}
  </section>;
}

function DiffSnapshot({ label, stamp, value, digest }: { label: string; stamp?: string; value: unknown; digest: string }) {
  const [snapshot, setSnapshot] = useState<ArchivedSnapshot | null>(null);
  const [error, setError] = useState("");
  const hasDigest = digestPattern.test(digest);
  useEffect(() => {
    if (!hasDigest) return;
    const abort = new AbortController();
    readAuditSnapshot({ label, url: "", sha256: digest }, abort.signal).then(
      result => { if (!abort.signal.aborted) setSnapshot(result); },
      failure => { if (!abort.signal.aborted) setError(failure.message || "未找到冻结快照。"); },
    );
    return () => abort.abort();
  }, [digest, hasDigest, label]);
  return <div className="pv-audit-card pv-audit-diff-side">
    <h3>{label}</h3><p className="pv-audit-muted">{auditableInstant(stamp)}</p>
    <p className="pv-audit-claim-value">{formatValue(value)}</p>
    {hasDigest && <SourceActions source={{ url: "", label, sha256: digest }} />}
    {error && <p role="alert">{error}</p>}
    {hasDigest && !error && !snapshot && <p role="status">正在读取本地快照…</p>}
    {snapshot?.text && <pre tabIndex={0} className="pv-audit-document">{snapshot.text}</pre>}
  </div>;
}

function DiffPanel({ change }: { change?: WorkspaceChange }) {
  if (!change) return <p className="pv-audit-empty">当前项目暂无可对比的两期冻结观测。</p>;
  const before = change.kind === "readme" && typeof change.previousValue === "string" && digestPattern.test(change.previousValue)
    ? change.previousValue : change.beforeSha256;
  const after = change.kind === "readme" && typeof change.currentValue === "string" && digestPattern.test(change.currentValue)
    ? change.currentValue : change.afterSha256;
  return <div className="pv-audit-diff">
    <div><h3>{change.title}</h3><p className="pv-audit-muted">{change.detail}</p></div>
    {change.textDiff && <details open className="pv-audit-card">
      <summary>文本差异</summary>
      <pre className="pv-audit-document">{change.textDiff.split("\n").map((line, index) =>
        <span key={index} data-diff={line.startsWith("+") ? "added" : line.startsWith("-") ? "removed" : undefined}>{line + "\n"}</span>)}</pre>
    </details>}
    <div className="pv-audit-diff-grid">
      <DiffSnapshot key={"before" + before} label="上次留存" stamp={change.previousObservedAt || change.beforeObservedAt}
        value={change.previousValue} digest={before} />
      <DiffSnapshot key={"after" + after} label="本次留存" stamp={change.afterObservedAt || change.observedAt}
        value={change.currentValue} digest={after} />
    </div>
  </div>;
}

function OpenDrawer({ request, onClose }: { request: AuditDrawerRequest; onClose: () => void }) {
  const drawer = useRef<HTMLDialogElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const id = useId();
  const sources = request.evidence ?? [];
  const claims = request.claims ?? [];
  const available = request.change ? tabs : tabs.slice(0, 3);
  const [tab, setTab] = useState<AuditTab>(request.initialTab ?? (request.focusEvidence ? "sources" : request.change ? "diff" : claims.length ? "claims" : "sources"));
  const focused = sources.findIndex(source => request.focusEvidence && matchesSource(source, request.focusEvidence));
  const firstReadable = sources.findIndex(source => (source.sha256 && digestPattern.test(source.sha256)) || source.allowLatest);
  const [selected, setSelected] = useState(focused);
  const highlighted = tab === "sources" ? selected : -1;

  useEffect(() => {
    const panel = drawer.current;
    const previous = document.activeElement;
    panel?.showModal();
    return () => {
      panel?.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true });
    };
  }, []);

  useEffect(() => {
    const panel = content.current;
    if (!panel) return;
    const target = panel.querySelector<HTMLElement>("[data-audit-focus]");
    if (target) {
      target.scrollIntoView({ block: "nearest" });
      if (document.activeElement?.getAttribute("role") !== "tab") target.focus({ preventScroll: true });
    } else {
      panel.scrollTop = 0;
      document.getElementById(`${id}-${tab}`)?.focus();
    }
  }, [highlighted, request.focusClaim, tab, id]);

  function selectTab(event: KeyboardEvent<HTMLButtonElement>) {
    const index = available.findIndex(([key]) => key === tab);
    const key = event.key;
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(key)) return;
    event.preventDefault();
    const next = key === "Home" ? 0 : key === "End" ? available.length - 1
      : (index + (key === "ArrowRight" ? 1 : -1) + available.length) % available.length;
    setTab(available[next][0]);
    document.getElementById(`${id}-${available[next][0]}`)?.focus();
  }

  function viewSource(index: number) {
    setSelected(index);
    setTab("sources");
  }

  function viewSnapshot(index: number) {
    setSelected(index);
    setTab("snapshot");
  }

  return <dialog ref={drawer} className="pv-audit-drawer" aria-labelledby={id + "-title"} aria-describedby={id + "-subject"} aria-modal="true"
    onCancel={event => { event.preventDefault(); onClose(); }}
    onClick={event => {
      if (event.target === event.currentTarget && event.clientX < event.currentTarget.getBoundingClientRect().left) onClose();
    }}>
    <header className="pv-audit-header">
      <span className="pv-audit-emblem" aria-hidden="true"><IconShield /></span>
      <div>
        <h2 id={id + "-title"}>证据核对</h2>
        <p id={id + "-subject"} className="pv-audit-muted" title={request.title}>{request.title}</p>
      </div>
      <button type="button" className="pv-audit-close" aria-label="关闭证据核对" title="关闭（Esc）" onClick={onClose}><IconClose /></button>
    </header>
    <div className="pv-audit-tabs" role="tablist" aria-label="证据内容">
      {available.map(([key, label]) => <button type="button" role="tab" aria-selected={tab === key} tabIndex={tab === key ? 0 : -1}
        key={key} id={`${id}-${key}`} aria-controls={id + "-panel"} onClick={() => setTab(key)} onKeyDown={selectTab}>{label}</button>)}
    </div>
    <div ref={content} id={id + "-panel"} role="tabpanel" tabIndex={0} aria-labelledby={`${id}-${tab}`} className="pv-audit-content">
      {tab === "claims" && <ClaimsPanel claims={claims} sources={sources} focus={request.focusClaim} onSource={viewSource} />}
      {tab === "sources" && <SourcesPanel sources={sources} selected={selected} onRead={viewSnapshot} />}
      {tab === "snapshot" && <SnapshotReader sources={sources} selected={selected >= 0 ? selected : firstReadable} onSelect={setSelected} />}
      {tab === "diff" && <DiffPanel change={request.change} />}
    </div>
  </dialog>;
}

export function AuditEvidenceDrawer({ request, onClose }: { request: AuditDrawerRequest | null; onClose: () => void }) {
  return request ? <OpenDrawer key={`${request.title}|${request.focusClaim ?? ""}|${request.focusEvidence ?? ""}|${request.initialTab ?? ""}`}
    request={request} onClose={onClose} /> : null;
}
