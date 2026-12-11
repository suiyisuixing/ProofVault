import React, { useEffect, useState } from "react";
import { RawSnapshotView, RunAuditDetail, RunAuditSummary } from "../types/intelligence";
import { fetchAuditRuns, fetchRawSnapshot, runSnapshotLabel, fetchRunAuditDetail } from "../services/apiClient";
import { IconAuditLog, IconChevronDown, IconClose, IconExternal } from "./Icons";

interface Props {
  backendOnline: boolean;
}

export const RunAuditView: React.FC<Props> = ({ backendOnline }) => {
  const [runs, setRuns] = useState<RunAuditSummary[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string>("");
  const [detail, setDetail] = useState<RunAuditDetail | null>(null);
  const [foldQueries, setFoldQueries] = useState(false);
  const [foldUrls, setFoldUrls] = useState(false);
  const [foldAi, setFoldAi] = useState(false);
  const [snapshotResult, setRawSnap] = useState<(RawSnapshotView & { jobId: string }) | null>(null);
  const rawSnap = snapshotResult?.jobId === selectedJobId ? snapshotResult : null;

  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    setRuns([]);
    setSelectedJobId("");
    setRawSnap(null);
    setError("");
    if (!backendOnline) return;
    fetchAuditRuns().then(list => {
      if (cancelled) return;
      setRuns(list);
      setSelectedJobId(list[0]?.jobId ?? "");
    }).catch(() => { if (!cancelled) setError("审计列表读取失败。"); });
    return () => { cancelled = true; };
  }, [backendOnline]);

  useEffect(() => {
    let cancelled = false;
    setDetail(null);
    setRawSnap(null);
    if (!backendOnline || !selectedJobId) return;
    setError("");
    fetchRunAuditDetail(selectedJobId).then(d => {
      if (!cancelled) setDetail(d);
    }).catch(() => { if (!cancelled) setError("运行明细读取失败。"); });
    return () => { cancelled = true; };
  }, [backendOnline, selectedJobId]);

  return (
    <main className="flex-1 min-h-0 flex flex-col overflow-hidden bg-[var(--pv-surface)]">
      <header className="px-5 py-3.5 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)]">
        <h2 className="flex items-center gap-2 text-sm font-bold text-[var(--pv-text)]">
          <IconAuditLog /> 运行审计记录
        </h2>
      </header>

      {error && <p role="alert" className="px-4 py-2">{error}</p>}
      <div className="flex-1 grid grid-cols-1 grid-rows-[minmax(0,1fr)_minmax(0,2fr)] md:grid-cols-12 md:grid-rows-1 min-h-0 overflow-hidden text-xs">
        {/* Left Run History */}
        <aside className="md:col-span-4 border-b md:border-b-0 md:border-r border-[var(--pv-border)] bg-[var(--pv-bg-elevated)] overflow-y-auto divide-y divide-[var(--pv-border)]">
          {runs.length === 0 ? (
            <div className="p-6 text-center text-[var(--pv-text-muted)]">
              {backendOnline
                ? "尚无运行审计记录。"
                : "本地引擎尚未连接，连接后可查阅全部历史抓取证据。"}
            </div>
          ) : (
            runs.map(r => (
              <button
                key={r.jobId}
                type="button"
                aria-pressed={selectedJobId === r.jobId}
                onClick={() => setSelectedJobId(r.jobId)}
                className={`w-full text-left p-3.5 cursor-pointer transition-colors space-y-1 ${
                  selectedJobId === r.jobId
                    ? "bg-[var(--pv-surface-selected)]"
                    : "hover:bg-[var(--pv-surface-subtle)]"
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-bold text-[var(--pv-text)]">
                    [{r.mode.toUpperCase()}] {r.query || "全网巡航"}
                  </span>
                  <span
                    className={`mono px-1.5 py-0.5 rounded ${
                      r.status === "done"
                        ? "bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)]"
                        : "bg-[var(--pv-stale-bg)] text-[var(--pv-stale-fg)]"
                    }`}
                  >
                    {r.status}
                  </span>
                </div>
                <div className="mono text-[var(--pv-text-muted)]">
                  运行时刻：{r.startedAt}（耗时 {(r.durationMs / 1000).toFixed(1)}s）
                </div>
                <div className="text-[var(--pv-text-secondary)]">
                  发现 {r.discoveredUrlsCount} 源 · 抓取成功 {r.fetchedOkCount} · 拦截拒收 {r.rejectedCount} · 入库 +{r.addedCount}
                </div>
              </button>
            ))
          )}
        </aside>

        {/* Right Collapsible Full Audit Trace */}
        <section className="md:col-span-8 p-4 overflow-y-auto space-y-3">
          {!detail ? (
            <div className="text-[var(--pv-text-muted)] p-4">选择左侧任意一次运行记录，查看完整公开抓取与核验过程。</div>
          ) : (
            <>
              {/* Section 1: Queries */}
              <div className="rounded-xl border border-[var(--pv-border)] overflow-hidden">
                <button
                  type="button"
                  onClick={() => setFoldQueries(v => !v)}
                  className="w-full px-3.5 py-2.5 bg-[var(--pv-bg-elevated)] flex items-center justify-between font-bold text-[var(--pv-text)]"
                >
                  <span>1. 实际发出的检索查询与信源发现通道 ({detail.queriesExecuted.length})</span>
                  <IconChevronDown className={`w-4 h-4 transition-transform ${foldQueries ? "-rotate-90" : ""}`} />
                </button>
                {!foldQueries ? (
                  <div className="p-3.5 flex flex-wrap gap-1.5">
                    {detail.queriesExecuted.map((q, i) => (
                      <span
                        key={i}
                        className="px-2.5 py-1 rounded-md bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] mono text-[var(--pv-text-secondary)]"
                      >
                        {q}
                      </span>
                    ))}
                  </div>
                ) : null}
              </div>

              {/* Section 2: URL HTTP Fetch & Rejection Trace */}
              <div className="rounded-xl border border-[var(--pv-border)] overflow-hidden">
                <button
                  type="button"
                  onClick={() => setFoldUrls(v => !v)}
                  className="w-full px-3.5 py-2.5 bg-[var(--pv-bg-elevated)] flex items-center justify-between font-bold text-[var(--pv-text)]"
                >
                  <span>2. 逐 URL 真实 HTTP 抓取、拒收原因与本地原始快照 ({detail.urlLogs.length})</span>
                  <IconChevronDown className={`w-4 h-4 transition-transform ${foldUrls ? "-rotate-90" : ""}`} />
                </button>
                {!foldUrls ? (
                  <div className="divide-y divide-[var(--pv-border)]">
                    {detail.urlLogs.map((u, i) => (
                      <div key={i} className="p-3 space-y-1">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span
                            className={`mono px-2 py-0.5 rounded font-semibold ${
                              u.outcome === "accepted"
                                ? "bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)]"
                                : "bg-[var(--pv-stale-bg)] text-[var(--pv-stale-fg)]"
                            }`}
                          >
                            HTTP {u.httpCode} · {u.outcome === "accepted" ? "已核验接收" : "已拦截拒收"} ({u.reason})
                          </span>
                          <div className="flex items-center gap-2">
                            <span className="mono text-[var(--pv-text-muted)]">
                              {(u.bytes / 1024).toFixed(1)} KB · {u.durationMs} ms
                            </span>
                            {u.snapshotPath ? (
                              <button
                                type="button"
                                onClick={async () => {
                                  setRawSnap(null);
                                  const snap = await fetchRawSnapshot(u.url, u.snapshotSha256).catch(() => null);
                                  if (snap) setRawSnap({ ...snap, jobId: selectedJobId });
                                  else setError("原文快照读取失败。");
                                }}
                                className="px-2 py-0.5 rounded bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] font-semibold text-[var(--pv-link)]"
                              >
                                查原始快照
                              </button>
                            ) : null}
                            <a
                              href={u.url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-0.5 text-[var(--pv-link)] mono hover:underline"
                            >
                              外链
                              <IconExternal />
                            </a>
                          </div>
                        </div>
                        <div className="mono text-[var(--pv-text-muted)] break-all">{u.url}</div>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>

              {/* Section 3: AI Extraction & Anti-Hallucination Gate */}
              <div className="rounded-xl border border-[var(--pv-border)] overflow-hidden">
                <button
                  type="button"
                  onClick={() => setFoldAi(v => !v)}
                  className="w-full px-3.5 py-2.5 bg-[var(--pv-bg-elevated)] flex items-center justify-between font-bold text-[var(--pv-text)]"
                >
                  <span>3. AI 模型调用链路与防幻觉逐字核验放行/剔除账单 ({detail.aiAudits.length})</span>
                  <IconChevronDown className={`w-4 h-4 transition-transform ${foldAi ? "-rotate-90" : ""}`} />
                </button>
                {!foldAi ? (
                  <div className="divide-y divide-[var(--pv-border)]">
                    {detail.aiAudits.length === 0 ? (
                      <div className="p-3 text-[var(--pv-text-muted)]">
                        本次运行采用纯确定性零 Token 规则提取，未调用外部大模型，所有数据直接源自网页/API 原文。
                      </div>
                    ) : (
                      detail.aiAudits.map((a, i) => (
                        <div key={i} className="p-3 space-y-1">
                          <div className="flex items-center justify-between">
                            <span className="font-bold text-[var(--pv-text)]">{a.projectName}</span>
                            <span className="mono text-[var(--pv-text-secondary)]">
                              引擎链：{a.attemptedProviders.join(" → ")}（生效：{a.activeProvider}）
                            </span>
                          </div>
                          {a.acceptedFields.length > 0 ? (
                            <div className="text-[var(--pv-verified-fg)]">
                              原文核验放行：{a.acceptedFields.join("；")}
                            </div>
                          ) : null}
                          {a.rejectedHallucinations.length > 0 ? (
                            <div className="text-[var(--pv-stale-fg)]">
                              幻觉拦截剔除：{a.rejectedHallucinations.join("；")}
                            </div>
                          ) : null}
                          <div className="text-[var(--pv-text-muted)]">{a.note}</div>
                        </div>
                      ))
                    )}
                  </div>
                ) : null}
              </div>
            </>
          )}
        </section>
      </div>

      {rawSnap ? (
        <div
          className="fixed inset-0 z-50 bg-black/65 flex items-center justify-center p-6"
          onClick={() => setRawSnap(null)}
        >
          <div
            className="w-full max-w-3xl rounded-2xl bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] overflow-hidden"
            onClick={e => e.stopPropagation()}
          >
            <div className="px-4 py-3 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex items-center justify-between">
              <div className="min-w-0 pr-4">
                <p className="text-sm font-semibold">{runSnapshotLabel(rawSnap)}</p>
                <p className="text-xs mono truncate">{rawSnap.url}</p>
              </div>
              <button type="button" aria-label="关闭快照" onClick={() => setRawSnap(null)}>
                <IconClose />
              </button>
            </div>
            <pre className="p-4 max-h-[65vh] overflow-y-auto whitespace-pre-wrap break-words text-xs mono text-[var(--pv-text-secondary)]">
              {rawSnap.latestText}
            </pre>
          </div>
        </div>
      ) : null}
    </main>
  );
};
