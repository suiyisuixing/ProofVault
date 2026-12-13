import { useState } from "react";
import { IconSearch } from "./Icons";
import { isNativeMacShell } from "../services/apiClient";

type Mode = "combined" | "local" | "diligence";

interface Props {
  localOnly: boolean;
  backendOnline: boolean;
  onSearch: (query: string, local: boolean) => void;
  onDiligence: (target: { query: string }) => void;
}

export function QuickSearch({ localOnly, backendOnline, onSearch, onDiligence }: Props) {
  const [preferred, setPreferred] = useState<Mode>("combined");
  const [text, setText] = useState("");
  const mode = localOnly && preferred === "combined" ? "local" : preferred;
  const diligence = mode === "diligence";
  const action = diligence ? "快速尽调" : mode === "local" ? "库内搜索" : "全网搜索";
  const canSubmit = Boolean(text.trim()) && (diligence || backendOnline && text.length <= 240);
  return (
    <form role="search" aria-label="搜索线索或快速尽调" className="executive-search macos-no-drag"
      onSubmit={event => {
        event.preventDefault();
        if (!canSubmit) return;
        if (diligence) onDiligence({ query: text.trim() });
        else onSearch(text.trim(), mode === "local");
        setText("");
      }}>
      <select aria-label="搜索用途" value={mode} onChange={event => setPreferred(event.target.value as Mode)}>
        <option value="combined" disabled={localOnly}>全网搜索</option>
        <option value="local">库内搜索</option>
        <option value="diligence">快速尽调</option>
      </select>
      <input type="search" title={isNativeMacShell() ? "聚焦搜索框 (⌥⌘F)" : undefined}
        aria-label={diligence ? "快速尽调项目名称或链接" : action + "关键词"}
        placeholder={diligence ? "项目名称或链接" : "论文、项目、赛事"}
        maxLength={diligence ? 500 : 240} value={text}
        onChange={event => {
          // A query typed offline stays local even when connectivity returns.
          if (mode === "local") setPreferred("local");
          setText(event.target.value);
        }} />
      {!diligence && text.length > 240 && <span role="alert" className="text-xs shrink-0 text-[var(--pv-stale-fg)]">限 240 字</span>}
      <button type="submit" aria-label={"打开" + action} title={action} disabled={!canSubmit}>
        <IconSearch className="h-4 w-4" />
      </button>
    </form>
  );
}
