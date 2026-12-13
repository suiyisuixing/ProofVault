import { deepseekModelLabel } from "../data/modelCatalog";
import React, { useEffect, useRef, useState } from "react";
import { ContentSection, RegionScope, SystemSettingsView } from "../types/intelligence";
import { IconClose, IconRefresh } from "./Icons";

interface Props {
  openSection: ContentSection;
  settings: SystemSettingsView;
  onCancel: () => void;
  onConfirm: (params: {
    section: ContentSection;
    customTopicQuery: string;
    regionScope: RegionScope;
    disableFutureConfirm: boolean;
  }) => void;
}

export const UpdateConfirmModal: React.FC<Props> = ({
  openSection,
  settings,
  onCancel,
  onConfirm
}) => {
  const [regionScope, setRegionScope] = useState(settings.defaultRegionScope);
  const [topicQuery, setTopicQuery] = useState("");
  const [dontAskAgain, setDontAskAgain] = useState(false);

  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const panel = dialog.current;
    const previous = document.activeElement;
    panel?.showModal();
    return () => {
      panel?.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true });
    };
  }, []);

  const sectionTitle =
    openSection === "all"
      ? settings.enabledSections
          .map(s => (s === "papers" ? "论文迭代" : s === "awards" ? "比赛获奖" : "GitHub 开源"))
          .join("、")
      : openSection === "papers"
      ? "论文迭代"
      : openSection === "awards"
      ? "比赛获奖"
      : "GitHub 开源";

  const langText =
    settings.outputLanguage === "zh"
      ? "中文"
      : settings.outputLanguage === "en"
      ? "英文"
      : "保留原语言";

  const activeModelText =
    settings.aiProviderMode === "rules_only"
      ? "纯本地规则整理（¥0）"
      : settings.aiProviderMode === "local_only" || settings.aiProviderMode === "local_primary"
      ? `本地部署模型 (${settings.localLlmModel} · ¥0)`
      : settings.aiProviderMode === "google_only" || settings.aiProviderMode === "google_primary"
      ? `Google Gemini (${settings.googleModel})`
      : `DeepSeek (${deepseekModelLabel(settings.deepseekBaseUrl, settings.deepseekModel)})`;

  return (
    <dialog ref={dialog} aria-labelledby="confirm-update-heading"
      className="m-auto w-[min(28rem,94vw)] max-h-[92dvh] overflow-y-auto rounded-xl bg-[var(--pv-surface)] text-[var(--pv-text)] border border-[var(--pv-border)] text-sm backdrop:bg-black/40"
      onCancel={event => { event.preventDefault(); onCancel(); }}
      onClick={event => { if (event.target === event.currentTarget) onCancel(); }}>
      <div>
        <header className="px-5 py-3.5 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex items-center justify-between">
          <h3 id="confirm-update-heading" className="text-base font-semibold">采集今日线索</h3>
          <button
            type="button"
            onClick={onCancel}
            aria-label="关闭确认框"
            className="p-1 rounded-lg text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
          >
            <IconClose />
          </button>
        </header>

        <div className="p-5 space-y-4">
          <div className="p-3.5 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-1.5 text-[var(--pv-text-secondary)]">
            <div>
              <span className="mr-3 font-semibold text-[var(--pv-text)]">采集内容</span>
              {sectionTitle}
            </div>
            <label className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-[var(--pv-text)]">采集地区</span>
              <select
                value={regionScope}
                onChange={e => setRegionScope(e.target.value as RegionScope)}
                className="px-2 py-1 rounded-md bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)]"
              >
                <option value="all">全球</option>
                <option value="cn">仅国内</option>
                <option value="global">仅国外</option>
              </select>
            </label>
            <div>
              <span className="mr-3 font-semibold text-[var(--pv-text)]">输出语言</span>
              {langText}
            </div>
            <div>
              <span className="mr-3 font-semibold text-[var(--pv-text)]">使用模型</span>
              {activeModelText}
            </div>
          </div>

          <label className="block space-y-1">
            <span className="font-semibold text-[var(--pv-text)]">
              关键词（选填）
            </span>
            <input
              type="text"
              value={topicQuery}
              onChange={e => setTopicQuery(e.target.value)}
              placeholder={
                openSection === "papers"
                  ? "例如：RAG attribution, Agentic RL, 多模态文档理解…"
                  : "例如：挑战杯人工智能、MCP Agent、语音转写…"
              }
              className="w-full px-3 py-2 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text)]"
            />
          </label>

          <label className="flex items-center gap-2 cursor-pointer text-[var(--pv-text-secondary)]">
            <input
              type="checkbox"
              checked={dontAskAgain}
              onChange={e => setDontAskAgain(e.target.checked)}
            />
            <span>下次直接采集，可在设置中恢复确认</span>
          </label>

          <p className="text-xs text-[var(--pv-text-muted)]">采集后自动归档，并生成 Markdown 文档。</p>
          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={onCancel}
              className="px-3.5 py-2 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] font-semibold hover:text-[var(--pv-text)]"
            >
              取消
            </button>
            <button
              type="button"
              onClick={() =>
                onConfirm({
                  section: openSection,
                  customTopicQuery: topicQuery.trim(),
                  regionScope,
                  disableFutureConfirm: dontAskAgain
                })
              }
              className="px-4 py-2 rounded-xl bg-[var(--pv-primary)] hover:bg-[var(--pv-primary-hover)] text-[var(--pv-primary-fg)] font-semibold inline-flex items-center gap-1.5"
            >
              <IconRefresh />
              <span>确认采集</span>
            </button>
          </div>
        </div>
      </div>
    </dialog>
  );
};
