import { useState } from "react";
import { deepseekModelLabel, DEEPSEEK_MODEL_VERSIONS, GOOGLE_GEMINI_MODEL_VERSIONS } from "../data/modelCatalog";
import type { SettingsUpdatePayload, SystemSettingsView } from "../types/intelligence";
import { IconChevronDown, IconCpu } from "./Icons";

interface Props {
  settings: SystemSettingsView;
  backendOnline: boolean;
  onSave: (payload: SettingsUpdatePayload) => Promise<void>;
  onOpenSettings: () => void;
}

export function QuickModelSelect({ settings, backendOnline, onSave, onOpenSettings }: Props) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const groups = [
    {
      provider: "deepseek", field: "deepseekModel", label: "DeepSeek", current: settings.deepseekModel,
      enabled: settings.hasDeepseekApiKey,
      models: [...DEEPSEEK_MODEL_VERSIONS.map(model => model.id), ...settings.deepseekCandidateModels]
    },
    {
      provider: "google", field: "googleModel", label: "Google Gemini", current: settings.googleModel,
      enabled: settings.hasGoogleApiKey,
      models: [...GOOGLE_GEMINI_MODEL_VERSIONS.map(model => model.id), ...settings.googleCandidateModels]
    },
    {
      provider: "local", field: "localLlmModel", label: "本地部署", current: settings.localLlmModel,
      enabled: Boolean(settings.localLlmBaseUrl && settings.localLlmModel), models: []
    }
  ] as const;
  const active = groups.find(group => settings.aiProviderMode.startsWith(group.provider + "_"));
  const value = active ? `${active.provider}:${active.current}` : "rules";

  const choose = async (option: string) => {
    setError("");
    if (option === "settings") {
      onOpenSettings();
      return;
    }
    if (!backendOnline || saving || option === value) return;

    let patch: SettingsUpdatePayload = { aiProviderMode: "rules_only" };
    if (option !== "rules") {
      const group = groups.find(item => option.startsWith(item.provider + ":"));
      if (!group?.enabled) return;
      const model = option.slice(group.provider.length + 1);
      const route = group.provider === "local" ||
        (settings.aiProviderMode !== "rules_only" && settings.aiProviderMode.endsWith("_only"))
        ? "only"
        : "primary";
      patch = { aiProviderMode: `${group.provider}_${route}`, [group.field]: model };
    }

    setSaving(true);
    try {
      await onSave(patch);
    } catch {
      setError("模型未保存，请检查本地引擎后重试。");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="relative min-w-0 max-w-full">
      <IconCpu className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--pv-text-secondary)]" />
      <select
        aria-label="首选 AI 模型"
        aria-busy={saving}
        title={backendOnline ? "切换首选模型" : "连接本地引擎后可切换模型"}
        value={value}
        disabled={saving || !backendOnline}
        onChange={event => void choose(event.currentTarget.value)}
        className="max-w-[min(15rem,75vw)] appearance-none truncate rounded-lg border border-[var(--pv-border)] bg-[var(--pv-surface)] py-1 pl-8 pr-7 text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] disabled:opacity-60"
      >
        {active && !active.current && <option value={value} disabled>未指定模型</option>}
        {groups.map(group => (
          <optgroup key={group.provider} label={group.enabled ? group.label : `${group.label}（需先配置）`} disabled={!group.enabled}>
            {[...new Set([...group.models, group.current].filter(Boolean))].map(model => (
              <option key={model} value={`${group.provider}:${model}`}>
                {group.provider === "deepseek" ? deepseekModelLabel(settings.deepseekBaseUrl, model)
                  : group.provider === "local" ? `本地 ${model}` : model}
              </option>
            ))}
          </optgroup>
        ))}
        <option value="rules">纯规则 · ¥0</option>
        <option value="settings">模型与网络设置…</option>
      </select>
      <IconChevronDown className="pointer-events-none absolute right-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--pv-text-secondary)]" />
      {error && (
        <p role="alert" className="absolute right-0 top-full z-40 mt-1 w-max max-w-56 rounded-lg border border-[var(--pv-border)] bg-[var(--pv-surface)] p-2 text-[var(--pv-text)]">
          {error}
        </p>
      )}
    </div>
  );
}
