import React, { useEffect, useState } from "react";
import { RawSnapshotView, RunAuditDetail, RunAuditSummary } from "../types/intelligence";
import { fetchAuditRuns, fetchRawSnapshot, fetchRunAuditDetail } from "../services/apiClient";
import { IconAuditLog, IconChevronDown, IconClose, IconExternal } from "./Icons";

interface Props {
  open: boolean;
  onClose: () => void;
  backendOnline: boolean;
}

export const RunAuditModal: React.FC<Props> = ({ open, onClose, backendOnline }) => {
  const [runs, setRuns] = useState<RunAuditSummary[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string>("");
  const [detail, setDetail] = useState<RunAuditDetail | null>(null);
  const [foldQueries, setFoldQueries] = useState(false);
  const [foldUrls, setFoldUrls] = useState(false);
  const [foldAi, setFoldAi] = useState(false);
  const [rawSnap, setRawSnap] = useState<RawSnapshotView | null>(null);

  useEffect(() => {
    if (!open || !backendOnline) return;
    fetchAuditRuns()
      .then(list => {
        setRuns(list);
        if (list[0]) setSelectedJobId(list[0].jobId);
      })
      .catch(() => setRuns([]));
  }, [open, backendOnline]);

  useEffect(() => {
    if (!open || !backendOnline || !selectedJobId) {
      setDetail(null);
      return;
    }
    fetchRunAuditDetail(selectedJobId)
      .then(d => setDetail(d))
      .catch(() => setDetail(null));
  }, [open, backendOnline, selectedJobId]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
    >
      <div
        className="w-full max-w-5xl h-[82vh] rounded-2xl bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] flex flex-col overflow-hidden"
        onClick={e => e.stopPropagation()}
      >
        <header className="px-5 py-3.5 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex items-center justify-between">
          <div className="flex items-center gap-2">
            <IconAuditLog />
            <div>
              <h2 className="text-sm font-bold text-[var(--pv-text)]">
                历次运行爬取与 AI 核验全过程公开证据舱（可折叠审查 · 防质疑铁证）
              </h2>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
          >
            <IconClose />
          </button>
        </header>

        <div className="flex-1 grid grid-cols-1 md:grid-cols-12 min-h-0 overflow-hidden text-xs">
          {/* Left Run History */}
          <aside className="md:col-span-4 border-r border-[var(--pv-border)] bg-[var(--pv-bg-elevated)] overflow-y-auto divide-y divide-[var(--pv-border)]">
            {runs.length === 0 ? (
              <div className="p-6 text-center text-[var(--pv-text-muted)]">
                {backendOnline
                  ? "尚无运行审计记录。发起任意一次巡航、猎取或补录后，此处会永久记录每一次真实请求与 AI 核验过程。"
                  : "本地引擎尚未连接，连接后可查阅全部历史抓取证据。"}
              </div>
            ) : (
              runs.map(r => (
                <div
                  key={r.jobId}
                  onClick={() => setSelectedJobId(r.jobId)}
                  className={`p-3.5 cursor-pointer transition-colors space-y-1 ${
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
                </div>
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
                                    const snap = await fetchRawSnapshot(u.url).catch(() => null);
                                    if (snap) setRawSnap(snap);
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
                <span className="text-xs font-bold mono truncate pr-4">{rawSnap.url}</span>
                <button type="button" onClick={() => setRawSnap(null)}>
                  <IconClose />
                </button>
              </div>
              <pre className="p-4 max-h-[65vh] overflow-y-auto whitespace-pre-wrap break-words text-xs mono text-[var(--pv-text-secondary)]">
                {rawSnap.latestText}
              </pre>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
};
