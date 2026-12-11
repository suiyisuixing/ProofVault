import { useEffect, useState, type FormEvent } from "react";
import { anchorLabel, vitalityLabel } from "../researchReading";
import { exportDiligenceBrief, fetchBatchDiligence, runBatchDiligence } from "../services/apiClient";
import type { BatchDiligence } from "../types/workspace";
import {
  DiligenceReportView, SnapshotDownload, WorkspaceLink, WorkspaceTime, workspaceButton, workspaceField, workspacePrimary
} from "./DiligenceReportView";

const inputTypes = ["xlsx", "csv", "pdf"];
const localBatchKey = "pv_recent_diligence_batch";
const subtle = "text-sm text-[var(--pv-text-secondary)]";
const tableCell = "px-3 py-3 align-top";
const trackLabels = { software: "软件 / 数字技术", other: "其他学科", unknown: "赛道待核验" };

function encodeFile(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("无法读取名单文件，请重新选择。"));
    reader.onload = () => {
      const encoded = typeof reader.result === "string" && reader.result.split(",", 2)[1];
      if (!encoded) return reject(new Error("名单文件为空。"));
      resolve(encoded);
    };
    reader.readAsDataURL(file);
  });
}

export function BatchResults({ batch }: { batch: BatchDiligence }) {
  const [showAll, setShowAll] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [exportError, setExportError] = useState("");
  const { totals } = batch;
  const metrics = [
    ["名单总数", totals.total], ["软件类目标数", totals.software], ["已确认归属公开仓", totals.verifiedRepositories],
    ["确认赛后活跃", totals.postAwardActive], ["仅赛前提交 / 赛后停更", totals.stalled], ["未找到仓库或证据不足", totals.unresolved]
  ] as const;
  const rows = batch.rows.map((row, index) => ({ row, index }))
    .filter(({ row }) => showAll || row.softwareTrack !== "other");
  const active = selected === null ? null : batch.rows[selected];

  async function saveBrief() {
    setSaving(true);
    setExportError("");
    try {
      await exportDiligenceBrief("batch", batch.id);
    } catch (failure) {
      setExportError(failure instanceof Error ? failure.message : "无法保存调查简报。");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section aria-labelledby="batch-result-heading" className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <h3 id="batch-result-heading" className="text-lg font-bold">名单穿透核验总表</h3>
          <p className={subtle}>本批核验于 <WorkspaceTime value={batch.capturedAt} /></p>
        </div>
        <button type="button" className={workspaceButton} disabled={saving} onClick={() => void saveBrief()}>
          {saving ? "正在生成…" : "导出批量调查简报 .html"}
        </button>
      </div>
      {exportError && <p role="alert" className="text-sm text-[var(--pv-stale-fg)]">{exportError}</p>}
      <dl className="grid grid-cols-2 gap-x-5 gap-y-3 border-y border-[var(--pv-border)] py-3 sm:grid-cols-3">
        {metrics.map(([label, value]) => <div key={label}>
          <dt className="text-xs text-[var(--pv-text-secondary)]">{label}</dt>
          <dd className="font-semibold tabular-nums">{value}</dd>
        </div>)}
      </dl>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="inline-flex items-center gap-2 text-sm">
          <input type="checkbox" checked={showAll} onChange={event => {
            setShowAll(event.target.checked);
            if (!event.target.checked && active?.softwareTrack === "other") setSelected(null);
          }} />
          显示全学科原始记录
        </label>
        <SnapshotDownload sha256={batch.inputSha256} mimeType={batch.inputMimeType} label="保存输入名单快照" />
      </div>
      {rows.length ? <div className="overflow-x-auto border-y border-[var(--pv-border)]">
        <table aria-label="名单穿透核验总表" className="w-full min-w-[40rem] text-left text-sm">
          <thead className="bg-[var(--pv-surface-subtle)] text-xs text-[var(--pv-text-secondary)]">
            <tr>
              <th scope="col" className={tableCell}>作品 / 团队</th>
              <th scope="col" className={tableCell}>名单奖级</th>
              <th scope="col" className={tableCell}>赛道</th>
              <th scope="col" className={tableCell}>核验结论</th>
              <th scope="col" className={tableCell}>名单位置</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--pv-border)]">
            {rows.map(({ row, index }) => <tr key={index} className={selected === index ? "bg-[var(--pv-surface-subtle)]" : ""}>
              <td className={tableCell}>
                <button type="button" aria-expanded={selected === index} aria-controls="batch-row-proof"
                  className="text-start font-semibold text-[var(--pv-link)] hover:underline"
                  onClick={() => setSelected(current => current === index ? null : index)}>{row.title}</button>
                {row.institution && <p className="mt-1 text-xs text-[var(--pv-text-secondary)]">{row.institution}</p>}
              </td>
              <td className={tableCell}>{row.award || "待核验"}</td>
              <td className={tableCell}>{trackLabels[row.softwareTrack] || trackLabels.unknown}</td>
              <td className={tableCell}>
                {row.softwareTrack === "other" ? "未纳入软件穿透" : vitalityLabel(row.status)}
                {row.repositoryUrl && <div className="mt-1"><WorkspaceLink value={row.repositoryUrl}>公开仓库</WorkspaceLink></div>}
              </td>
              <td className={tableCell}>{row.anchor ? anchorLabel(row.anchor) : "—"}</td>
            </tr>)}
          </tbody>
        </table>
      </div> : <p className={subtle}>当前筛选下没有可展示的名单行。可打开「显示全学科原始记录」复查。</p>}
      <div id="batch-row-proof">
        {active && <section aria-label="逐项核验证据" className="space-y-3 rounded-xl border border-[var(--pv-border)] bg-[var(--pv-surface)] p-4 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--pv-border)] pb-2">
            <span className="text-xs text-[var(--pv-text-secondary)]">
              名单位置 {active.anchor ? anchorLabel(active.anchor) : "待核验"}
            </span>
            <SnapshotDownload sha256={batch.inputSha256} mimeType={batch.inputMimeType} label="保存这一行所在的名单原件" />
          </div>
          {active.error && <p className={subtle}>{active.error}</p>}
          {active.report ? <DiligenceReportView report={active.report} /> : <h4 className="font-bold">{active.title}</h4>}
        </section>}
      </div>
    </section>
  );
}

export function BatchDiligenceView({ backendOnline }: { backendOnline: boolean }) {
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [batch, setBatch] = useState<BatchDiligence | null>(null);
  const activeBatchId = batch && batch.status !== "done" ? batch.id : undefined;
  const running = Boolean(activeBatchId) || pending;

  useEffect(() => {
    if (!backendOnline) return;
    const recent = sessionStorage.getItem(localBatchKey);
    if (!recent) return;
    const controller = new AbortController();
    fetchBatchDiligence(recent, controller.signal).then(result => {
      if (!controller.signal.aborted) setBatch(current => current ?? result);
    }).catch(() => undefined);
    return () => controller.abort();
  }, [backendOnline]);

  useEffect(() => {
    if (!backendOnline || !activeBatchId) return;
    const controller = new AbortController();
    let next: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const result = await fetchBatchDiligence(activeBatchId!, controller.signal);
        if (controller.signal.aborted) return;
        setBatch(result);
        setError("");
        if (result.status === "done") return;
      } catch {
        if (controller.signal.aborted) return;
        setError("暂时无法读取核验进度，连接恢复后会自动读取。");
      }
      next = setTimeout(() => void poll(), 1500);
    }
    void poll();
    return () => { controller.abort(); clearTimeout(next); };
  }, [backendOnline, activeBatchId]);

  function selectFiles(files?: FileList | null) {
    setDragging(false);
    if (!files?.length || running) return;
    if (files.length > 1) return setError("每次核验一份名单，请选择一个文件。");
    const selected = files[0];
    if (!inputTypes.includes(selected.name.split(".").at(-1)?.toLowerCase() ?? "")) {
      return setError("请选择 .xlsx、.csv 或 .pdf 获奖名单。");
    }
    if (!selected.size || selected.size > 20 * 1024 * 1024) {
      return setError("请选择有内容且不超过 20 MiB 的文件。");
    }
    setError("");
    setFile(selected);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!backendOnline || running || !file && !text.trim()) return;
    setError("");
    setPending(true);
    try {
      const result = await runBatchDiligence(file ? { filename: file.name, content: await encodeFile(file) } : { text: text.trim() });
      setBatch(result);
      sessionStorage.setItem(localBatchKey, result.id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "无法完成这批核验，请检查名单后重试。");
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="space-y-6">
      <form className="space-y-4 border-b border-[var(--pv-border)] pb-5" onSubmit={event => void submit(event)}>
        <div className="grid gap-4 sm:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
          <label className="grid content-start gap-2 text-sm font-semibold">
            粘贴获奖名单
            <textarea className={workspaceField + " min-h-32 w-full resize-y"} rows={4} disabled={running || Boolean(file)}
              placeholder="每行一个项目，列用 | 分隔：作品名 | 学校或团队 | 赛事与奖级"
              aria-describedby="batch-official-help"
              value={text} onChange={event => setText(event.target.value)} />
            <span id="batch-official-help" className="text-xs font-normal text-[var(--pv-text-secondary)]">第 4 列可填官方 Devpost 项目链接。</span>
          </label>
          <div className="grid content-start gap-2" onDragOver={event => { event.preventDefault(); if (!running) setDragging(true); }}
            onDragLeave={() => setDragging(false)} onDrop={event => { event.preventDefault(); selectFiles(event.dataTransfer.files); }}>
            <p className="text-sm font-semibold">导入名单文件</p>
            <label className={`grid min-h-32 cursor-pointer place-content-center gap-2 rounded-lg border border-dashed px-4 py-4 text-center focus-within:outline-2 focus-within:outline-[var(--pv-primary)] ${dragging ? "border-[var(--pv-primary)] bg-[var(--pv-primary-soft)]" : "border-[var(--pv-border-strong)] bg-[var(--pv-surface)]"}`}>
              <span className="break-all text-sm font-semibold text-[var(--pv-link)]">{file?.name ?? "拖入名单或点击选择"}</span>
              <span className="text-xs text-[var(--pv-text-secondary)]">Excel .xlsx、.csv 或 .pdf</span>
              <input type="file" aria-label="选择获奖名单文件" className="sr-only" accept=".xlsx,.csv,.pdf" disabled={running}
                onChange={event => { selectFiles(event.target.files); event.target.value = ""; }} />
            </label>
            {file && <button type="button" disabled={running} onClick={() => setFile(null)}
              className="justify-self-start text-xs font-semibold text-[var(--pv-link)] hover:underline">移除文件</button>}
          </div>
        </div>
        <button type="submit" className={workspacePrimary} disabled={!backendOnline || running || !file && !text.trim()}>
          {running ? "正在核验名单…" : "开始批量穿透尽调"}
        </button>
        {running && <p role="status" className={subtle}>
          {activeBatchId && batch ? `已处理 ${batch.processed} / ${batch.totalToCheck} 个目标项目` : "正在读取名单。"}
        </p>}
        {error && <p role="alert" className="text-sm text-[var(--pv-stale-fg)]">{error}</p>}
      </form>
      {batch?.status === "done" && <BatchResults key={batch.id} batch={batch} />}
    </div>
  );
}
