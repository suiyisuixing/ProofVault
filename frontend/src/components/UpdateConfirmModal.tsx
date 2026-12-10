import React, { useEffect, useState } from "react";
import { ContentSection, SystemSettingsView } from "../types/intelligence";
import { IconClose, IconRefresh } from "./Icons";

interface Props {
  openSection: ContentSection | null;
  settings: SystemSettingsView;
  onCancel: () => void;
  onConfirm: (params: {
    section: ContentSection;
    customTopicQuery: string;
    disableFutureConfirm: boolean;
  }) => void;
}

export const UpdateConfirmModal: React.FC<Props> = ({
  openSection,
  settings,
  onCancel,
  onConfirm
}) => {
  const [topicQuery, setTopicQuery] = useState("");
  const [dontAskAgain, setDontAskAgain] = useState(false);

  useEffect(() => {
    if (openSection) {
      setTopicQuery("");
      setDontAskAgain(false);
    }
  }, [openSection]);

  if (!openSection) return null;

  const sectionTitle =
    openSection === "all"
      ? `今日全部启用板块（${settings.enabledSections
          .map(s => (s === "papers" ? "论文迭代" : s === "awards" ? "比赛获奖" : "GitHub 开源"))
          .join(" + ")}）`
      : openSection === "papers"
      ? "前沿论文与版本迭代板块"
      : openSection === "awards"
      ? "国内外比赛获奖板块"
      : "GitHub 开源项目板块";

  const scopeText =
    settings.defaultRegionScope === "cn"
      ? "仅国内信源 (CN)"
      : settings.defaultRegionScope === "global"
      ? "仅海外信源 (Global)"
      : "全球联合（国内外合并）";

  const langText =
    settings.outputLanguage === "zh"
      ? "统一生成中文文章"
      : settings.outputLanguage === "en"
      ? "统一生成英文文章 (English)"
      : "保持搜索出来的原始语言（中英文混合）";

  const activeModelText =
    settings.aiProviderMode === "rules_only"
      ? "纯本地规则整理（¥0）"
      : settings.aiProviderMode === "local_only" || settings.aiProviderMode === "local_primary"
      ? `本地部署模型 (${settings.localLlmModel} · ¥0)`
      : settings.aiProviderMode === "google_only" || settings.aiProviderMode === "google_primary"
      ? `Google Gemini (${settings.googleModel})`
      : `DeepSeek (${settings.deepseekModel})`;

  return (
    <div
      className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4"
      onClick={onCancel}
      role="dialog"
      aria-modal="true"
    >
      <div
        className="w-full max-w-md rounded-2xl bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] overflow-hidden text-xs"
        onClick={e => e.stopPropagation()}
      >
        <header className="px-5 py-3.5 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex items-center justify-between">
          <h3 className="text-sm font-bold text-[var(--pv-text)]">确认更新并生成每日 .md 文档</h3>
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
              <span className="font-semibold text-[var(--pv-text)]">更新板块：</span>
              {sectionTitle}
            </div>
            <div>
              <span className="font-semibold text-[var(--pv-text)]">生成范围：</span>
              {scopeText}
            </div>
            <div>
              <span className="font-semibold text-[var(--pv-text)]">输出语言：</span>
              {langText}
            </div>
            <div>
              <span className="font-semibold text-[var(--pv-text)]">使用模型：</span>
              {activeModelText}
            </div>
          </div>

          <label className="block space-y-1">
            <span className="font-semibold text-[var(--pv-text)]">
              本次聚焦主题或关键词（选填，留空则按该板块日常巡航更新）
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
            <span>以后点击板块更新按钮直接自动更新，不再每次弹出确认（可在设置中随时开启）</span>
          </label>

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
                  disableFutureConfirm: dontAskAgain
                })
              }
              className="px-4 py-2 rounded-xl bg-[var(--pv-primary)] hover:bg-[var(--pv-primary-hover)] text-[var(--pv-primary-fg)] font-semibold inline-flex items-center gap-1.5"
            >
              <IconRefresh />
              <span>确认更新并生成 .md</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
