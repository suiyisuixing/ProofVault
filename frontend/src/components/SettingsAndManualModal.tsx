import React, { useEffect, useRef, useState } from "react";
import {
  AiProviderMode,
  AutoRefreshMinutes,
  ConcreteSection,
  OutputLanguage,
  RegionScope,
  ScheduleRule,
  SettingsModalTab,
  SettingsUpdatePayload,
  SystemSettingsView,
  ThemeId,
  UpdaterStatus
} from "../types/intelligence";
import {
  deepseekModelLabel,
  DEEPSEEK_MODEL_VERSIONS,
  GOOGLE_GEMINI_MODEL_VERSIONS,
  LOCAL_LLM_PRESETS
} from "../data/modelCatalog";
import {
  canNativePickDirectory,
  checkGithubUpdate,
  DEFAULT_GITHUB_UPDATE_REPO,
  describeActiveEngineHost,
  downloadGithubUpdate,
  fetchUpdaterStatus,
  fetchResearch,
  fetchModelPrices,
  installGithubUpdate,
  probeLocalLlmModels,
  requestNativeChooseDirectory,
  requestNativeQuitForUpdate,
  syncObsidianVault
} from "../services/apiClient";
import {
  IconBook,
  IconCheck,
  IconClock,
  IconClose,
  IconCpu,
  IconDownload,
  IconExternal,
  IconFolder,
  IconGithub,
  IconRefresh,
  IconShield
} from "./Icons";
import type { ResearchResponse } from "../types/research";
import { THEME_OPTIONS } from "../theme/themes";
import { ResearchSourceDiagnostics } from "./ResearchView";

interface Props {
  openTab: SettingsModalTab | null;
  onClose: () => void;
  onOpenRunAudit?: () => void;
  onRefreshConnection?: () => Promise<boolean>;
  connectionLabel?: string;
  libraryCount?: number;
  theme?: ThemeId;
  onChangeTheme?: (theme: ThemeId) => void;
  backendOnline: boolean;
  appVersion: string;
  buildId?: string;
  isTrial: boolean;
  schedules: ScheduleRule[];
  onToggleSchedule: (id: string, enabled: boolean) => Promise<void>;
  onAddSchedule: (rule: { name: string; region: RegionScope; topics: string[]; cronExpr: string }) => Promise<void>;
  onRunScheduleNow: (rule: ScheduleRule) => Promise<void>;
  onManualSubmit: (payload: { url: string; extraUrls: string[]; region: "auto" | "cn" | "global"; topic: string }) => Promise<void>;
  settings: SystemSettingsView;
  onSaveSettings: (payload: SettingsUpdatePayload) => Promise<void>;
  updaterStatus: UpdaterStatus;
  onUpdaterStatusChange: (next: UpdaterStatus) => void;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

function normalizeRepoPreview(input: string): string {
  const trimmed = input.trim().replace(/\/+$/, "").replace(/\.git$/i, "");
  const match = trimmed.match(/^https:\/\/github\.com\/([^/\s]+\/[^/\s?#]+)$/i);
  return match ? match[1] : trimmed;
}

export const SettingsAndManualModal: React.FC<Props> = ({
  openTab,
  onClose,
  onOpenRunAudit,
  onRefreshConnection,
  connectionLabel,
  libraryCount,
  theme,
  onChangeTheme,
  backendOnline,
  appVersion,
  buildId,
  isTrial,
  schedules,
  onToggleSchedule,
  onAddSchedule,
  onRunScheduleNow,
  onManualSubmit,
  settings,
  onSaveSettings,
  updaterStatus,
  onUpdaterStatusChange
}) => {
  const mapInitialTab = (t: SettingsModalTab | null): SettingsModalTab => {
    if (!t || t === "settings") return "content";
    return t;
  };
  const [activeTab, setActiveTab] = useState<SettingsModalTab>(() => mapInitialTab(openTab));
  const [sources, setSources] = useState<ResearchResponse["sources"] | null>(null);
  const [checkingSources, setCheckingSources] = useState(false);
  useEffect(() => {
    if (!openTab || activeTab !== "sources" || !backendOnline) return;
    const controller = new AbortController();
    setCheckingSources(true);
    fetchResearch(controller.signal).then(result => {
      if (!controller.signal.aborted) setSources(result.sources);
    }).catch(() => {
      if (!controller.signal.aborted) setSources(null);
    }).finally(() => {
      if (!controller.signal.aborted) setCheckingSources(false);
    });
    return () => controller.abort();
  }, [openTab, activeTab, backendOnline]);

  // Tab 1: Daily Content, Scope, Language, Sections & Confirmation Preferences
  const [regionScope, setRegionScope] = useState<RegionScope>(settings.defaultRegionScope);
  const [updateSize, setUpdateSize] = useState(settings.defaultUpdateMaxItems);
  const [outputLang, setOutputLang] = useState<OutputLanguage>(settings.outputLanguage);
  const [sections, setSections] = useState<ConcreteSection[]>(settings.enabledSections);
  const [confirmBefore, setConfirmBefore] = useState<boolean>(settings.confirmBeforeUpdate);
  const [auditExpanded, setAuditExpanded] = useState<boolean>(settings.auditDefaultExpanded);
  const [contentSavedMsg, setContentSavedMsg] = useState<string>("");
  // Preferences arrive after mount. Use them until the user starts editing.
  const [feedDraft, setFeedInput] = useState<string | null>(null);
  const feedInput = feedDraft ?? (settings.researchFeedUrls ?? settings.researchFeedDefaults).join("\n");
  const [feedSavedMsg, setFeedSavedMsg] = useState("");

  // Tab 2: Multi-Engine, Multi-Version Pricing & Local LLM
  const [modelPrices, setModelPrices] = useState<Record<string, string>>({});
  const [aiMode, setAiMode] = useState<AiProviderMode>(settings.aiProviderMode);
  const [autoTryVersions, setAutoTryVersions] = useState<boolean>(settings.autoTryModelVersions);
  const [dsBaseUrl, setDsBaseUrl] = useState(settings.deepseekBaseUrl);
  const [dsModel, setDsModel] = useState(settings.deepseekModel);
  const [dsCandidates, setDsCandidates] = useState<string[]>(settings.deepseekCandidateModels);
  const [dsKey, setDsKey] = useState("");

  const [ggBaseUrl, setGgBaseUrl] = useState(settings.googleBaseUrl);
  const [ggModel, setGgModel] = useState(settings.googleModel);
  const [ggCandidates, setGgCandidates] = useState<string[]>(settings.googleCandidateModels);
  const [ggKey, setGgKey] = useState("");

  const [localBaseUrl, setLocalBaseUrl] = useState(settings.localLlmBaseUrl);
  const [localModel, setLocalModel] = useState(settings.localLlmModel);
  const [localKey, setLocalKey] = useState("");
  const [probedModels, setProbedModels] = useState<string[]>([]);
  const [probeMsg, setProbeMsg] = useState<string>("");
  const [probing, setProbing] = useState<boolean>(false);

  const [ghToken, setGhToken] = useState("");
  const [proxyUrl, setProxyUrl] = useState(settings.outboundProxy);
  const [cnOn, setCnOn] = useState(settings.enableCnSources);
  const [globalOn, setGlobalOn] = useState(settings.enableGlobalSources);
  const [modelsSavedMsg, setModelsSavedMsg] = useState("");

  // Tab 3: Obsidian Knowledge Base
  const [obsEnabled, setObsEnabled] = useState<boolean>(settings.obsidianEnabled);
  const [obsVaultPath, setObsVaultPath] = useState<string>(settings.obsidianVaultPath);
  const [obsSubfolder, setObsSubfolder] = useState<string>(settings.obsidianSubfolder);
  const [obsMsg, setObsMsg] = useState<string>("");
  const [obsError, setObsError] = useState<string>("");
  const [obsBusy, setObsBusy] = useState<boolean>(false);
  const [lastSync, setLastSync] = useState<{ destination: string; uri: string } | null>(null);
  const obsDestination = obsVaultPath.trim()
    ? `${obsVaultPath.trim().replace(/\/+$/, "")}/${obsSubfolder.trim() || "ProofVault"}`
    : "";
  const obsOpenUri = lastSync?.destination === obsDestination
    ? lastSync.uri
    : `obsidian://open?path=${encodeURIComponent(obsDestination)}`;

  // Tab 4: Schedules & Manual URL Entry
  const [schedName, setSchedName] = useState("每日 08:30 自动生成精选每日内容 (.md)");
  const [schedRegion, setSchedRegion] = useState<RegionScope>("all");
  const [schedCron, setSchedCron] = useState("30 8 * * *");
  const [scheduleBusy, setScheduleBusy] = useState(false);
  const [formError, setFormError] = useState("");
  const [scheduleMessage, setScheduleMessage] = useState("");
  const [manualUrl, setManualUrl] = useState("");
  const [extraUrl, setExtraUrl] = useState("");
  const [manualRegion, setManualRegion] = useState<"auto" | "cn" | "global">("auto");
  const [manualTopic, setManualTopic] = useState("前沿论文迭代");
  const [manualLoading, setManualLoading] = useState(false);
  const [manualMsg, setManualMsg] = useState("");

  // Tab 5: GitHub Auto-Updater
  const [repoInput, setRepoInput] = useState(settings.githubUpdateRepo);
  const targetRepo = normalizeRepoPreview(repoInput);
  const officialUpdate = targetRepo.toLowerCase() === DEFAULT_GITHUB_UPDATE_REPO.toLowerCase();
  const matchesRepo = targetRepo.toLowerCase() === updaterStatus.repo.toLowerCase();
  const [autoCheck, setAutoCheck] = useState(settings.autoUpdateCheck);
  const [autoDownload, setAutoDownload] = useState(settings.autoUpdateDownload);
  const [boardAutoMin, setBoardAutoMin] = useState<AutoRefreshMinutes>(settings.githubLeaderboardAutoMinutes);
  const [updaterBusy, setUpdaterBusy] = useState(false);
  const [updaterFeedback, setUpdaterFeedback] = useState("");
  const [updaterError, setUpdaterError] = useState("");
  const mountedRef = useRef(true);
  const dialog = useRef<HTMLDialogElement>(null);
  const feedField = useRef<HTMLTextAreaElement>(null);
  const jumpToFeeds = useRef(false);

  useEffect(() => {
    if (!openTab || activeTab !== "models" || !backendOnline) return;
    let cancelled = false;
    fetchModelPrices().then(prices => { if (!cancelled) setModelPrices(prices); })
      .catch(() => { if (!cancelled) setModelPrices({}); });
    return () => { cancelled = true; };
  }, [openTab, activeTab, backendOnline]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (openTab) setActiveTab(mapInitialTab(openTab));
  }, [openTab]);

  useEffect(() => {
    if (!openTab) {
      setDsKey("");
      setGgKey("");
      setLocalKey("");
      setGhToken("");
      setContentSavedMsg("");
      setFeedSavedMsg("");
      setFeedInput(null);
      setModelsSavedMsg("");
      setObsMsg("");
      setObsError("");
      return;
    }
    setRegionScope(settings.defaultRegionScope);
    setUpdateSize(settings.defaultUpdateMaxItems);
    setOutputLang(settings.outputLanguage);
    setSections(settings.enabledSections);
    setConfirmBefore(settings.confirmBeforeUpdate);
    setAuditExpanded(settings.auditDefaultExpanded);

    setAiMode(settings.aiProviderMode);
    setAutoTryVersions(settings.autoTryModelVersions);
    setDsBaseUrl(settings.deepseekBaseUrl);
    setDsModel(settings.deepseekModel);
    setDsCandidates(settings.deepseekCandidateModels);
    setGgBaseUrl(settings.googleBaseUrl);
    setGgModel(settings.googleModel);
    setGgCandidates(settings.googleCandidateModels);
    setLocalBaseUrl(settings.localLlmBaseUrl);
    setLocalModel(settings.localLlmModel);
    setProxyUrl(settings.outboundProxy);
    setCnOn(settings.enableCnSources);
    setGlobalOn(settings.enableGlobalSources);

    setObsEnabled(settings.obsidianEnabled);
    setObsVaultPath(settings.obsidianVaultPath);
    setObsSubfolder(settings.obsidianSubfolder);

    setRepoInput(settings.githubUpdateRepo);
    setAutoCheck(settings.autoUpdateCheck);
    setAutoDownload(settings.autoUpdateDownload);
    setBoardAutoMin(settings.githubLeaderboardAutoMinutes);
  }, [openTab, settings]);

  // A key typed before an endpoint edit must not follow it to a different service.
  useEffect(() => setDsKey(""), [dsBaseUrl]);
  useEffect(() => setGgKey(""), [ggBaseUrl]);
  useEffect(() => setLocalKey(""), [localBaseUrl]);

  useEffect(() => {
    if (!openTab || !backendOnline || isTrial) return;
    if (updaterStatus.state !== "downloading" && updaterStatus.state !== "checking") return;
    const timer = setInterval(async () => {
      const next = await fetchUpdaterStatus(appVersion);
      if (next && mountedRef.current) {
        onUpdaterStatusChange(next);
      }
    }, 320);
    return () => clearInterval(timer);
  }, [openTab, backendOnline, isTrial, updaterStatus.state, appVersion, onUpdaterStatusChange]);

  useEffect(() => {
    if (!openTab) return;
    const panel = dialog.current;
    const previous = document.activeElement;
    panel?.showModal();
    return () => {
      panel?.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true });
    };
  }, [openTab]);

  useEffect(() => {
    if (activeTab === "content" && jumpToFeeds.current) {
      jumpToFeeds.current = false;
      feedField.current?.focus({ preventScroll: true });
      feedField.current?.scrollIntoView({ block: "center" });
    }
  }, [activeTab]);

  useEffect(() => { setFormError(""); }, [activeTab, openTab]);

  if (!openTab) return null;

  const saveForm = async (action: () => Promise<void>) => {
    setFormError("");
    try {
      await action();
    } catch (error) {
      setFormError(error instanceof Error ? error.message : "操作失败，请重试。");
    }
  };

  const changeRule = async (action: () => Promise<void>, message: string) => {
    setScheduleBusy(true);
    setScheduleMessage("");
    await saveForm(async () => {
      await action();
      setScheduleMessage(message);
    });
    setScheduleBusy(false);
  };

  const toggleSectionEnabled = (sec: ConcreteSection) => {
    setSections(prev => {
      if (prev.includes(sec)) {
        return prev.length > 1 ? prev.filter(x => x !== sec) : prev;
      }
      return [...prev, sec];
    });
  };

  const toggleCandidateModel = (provider: "deepseek" | "google", modelId: string) => {
    if (provider === "deepseek") {
      setDsCandidates(prev =>
        prev.includes(modelId) ? (prev.length > 1 ? prev.filter(m => m !== modelId) : prev) : [...prev, modelId]
      );
    } else {
      setGgCandidates(prev =>
        prev.includes(modelId) ? (prev.length > 1 ? prev.filter(m => m !== modelId) : prev) : [...prev, modelId]
      );
    }
  };

  function modelOptions(provider: "deepseek" | "google") {
    const deepseek = provider === "deepseek";
    const versions = deepseek ? DEEPSEEK_MODEL_VERSIONS : GOOGLE_GEMINI_MODEL_VERSIONS;
    const candidates = deepseek ? dsCandidates : ggCandidates;
    const model = deepseek ? dsModel : ggModel;
    const selectModel = deepseek ? setDsModel : setGgModel;
    return (
      <details className="space-y-2">
        <summary className="cursor-pointer font-semibold text-[var(--pv-link)]">
          选择模型、备用版本与价格
        </summary>
        <p className="text-[var(--pv-text-muted)]">
          单选主用模型，勾选可自动轮换的版本。{" "}
          <a className="underline" target="_blank" rel="noreferrer"
            href={deepseek ? "https://api-docs.deepseek.com/quick_start/pricing/" : "https://aistudio.google.com/docs/pricing"}>
            {deepseek ? "DeepSeek" : "Google"} 官方价格表
          </a>
        </p>
        {versions.map(ver => (
          <div key={ver.id} className="py-2 space-y-1 border-t border-[var(--pv-border)]">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="flex flex-wrap items-center gap-1.5 font-semibold cursor-pointer">
                <input type="radio" name={provider + "-model"} checked={model === ver.id} onChange={() => selectModel(ver.id)} className="accent-[var(--pv-primary)]" />
                {ver.name}
                <span className="mono font-normal text-[var(--pv-text-muted)]">{ver.id}</span>
              </label>
              <label className="inline-flex items-center gap-1">
                <input type="checkbox" aria-label={ver.name + " 自动轮换"} checked={candidates.includes(ver.id)}
                  disabled={candidates.length === 1 && candidates[0] === ver.id} onChange={() => toggleCandidateModel(provider, ver.id)}
                  className="accent-[var(--pv-primary)]" />
                自动轮换
              </label>
            </div>
            <p className="text-[var(--pv-text-muted)]">{ver.description}</p>
            <p className="tabular">{modelPrices[ver.id] || "费率见官方价格表。"}</p>
          </div>
        ))}
      </details>
    );
  }

  // GitHub Updater actions
  const handleToggleAutoCheck = async (nextVal: boolean) => {
    setAutoCheck(nextVal);
    setUpdaterError("");
    const nextDownload = nextVal ? autoDownload : false;
    if (!nextVal) setAutoDownload(false);
    try {
      await onSaveSettings({
        autoUpdateCheck: nextVal,
        autoUpdateDownload: nextDownload,
        githubUpdateRepo: repoInput.trim() ? normalizeRepoPreview(repoInput) : settings.githubUpdateRepo
      });
      onUpdaterStatusChange({
        ...updaterStatus,
        autoUpdateCheck: nextVal,
        autoUpdateDownload: nextDownload
      });
      setUpdaterFeedback(nextVal ? "已自动检查更新" : "已切换为手动检查更新模式");
    } catch (err) {
      setUpdaterError(err instanceof Error ? err.message : "保存自动更新开关失败");
    }
  };

  const handleToggleAutoDownload = async (nextVal: boolean) => {
    const effectiveCheck = nextVal ? true : autoCheck;
    setAutoDownload(nextVal);
    setAutoCheck(effectiveCheck);
    setUpdaterError("");
    try {
      await onSaveSettings({
        autoUpdateCheck: effectiveCheck,
        autoUpdateDownload: nextVal,
        githubUpdateRepo: repoInput.trim() ? normalizeRepoPreview(repoInput) : settings.githubUpdateRepo
      });
      onUpdaterStatusChange({
        ...updaterStatus,
        autoUpdateCheck: effectiveCheck,
        autoUpdateDownload: nextVal
      });
      setUpdaterFeedback(nextVal ? "已开启后台自动拉取安装包" : "已关闭后台自动下载");
    } catch (err) {
      setUpdaterError(err instanceof Error ? err.message : "保存自动拉取开关失败");
    }
  };

  const handleCheckLatest = async () => {
    if (!targetRepo) {
      setUpdaterError("请先输入 GitHub 发布仓库（例如 suiyisuixing/ProofVault）");
      return;
    }
    if (!backendOnline) {
      setUpdaterError("当前内置引擎尚未连接，请待本地引擎就绪后再检查。");
      return;
    }
    setUpdaterBusy(true);
    setUpdaterError("");
    setUpdaterFeedback("正在查询 GitHub Releases 最新正式版…");
    try {
      await onSaveSettings({
        githubUpdateRepo: targetRepo,
        autoUpdateCheck: officialUpdate && autoCheck,
        autoUpdateDownload: officialUpdate && autoDownload
      });
      setRepoInput(targetRepo);
      const checked = await checkGithubUpdate(targetRepo, appVersion);
      if (!mountedRef.current) return;
      onUpdaterStatusChange(checked);
      if (checked.error) {
        setUpdaterError(checked.error);
        setUpdaterFeedback("");
      } else if (checked.updateAvailable) {
        setUpdaterFeedback(officialUpdate
          ? `发现新版本 v${checked.latestVersion}，点击「一键拉取并更新」即可升级。`
          : `该仓库发布了 v${checked.latestVersion}。你可以手动下载文件并核实来源。`);
      } else {
        setUpdaterFeedback(`当前版本 v${checked.currentVersion} 已是最新正式版。`);
      }
    } catch (err) {
      if (!mountedRef.current) return;
      setUpdaterError(err instanceof Error ? err.message : "连接 GitHub Releases 失败");
      setUpdaterFeedback("");
    } finally {
      if (mountedRef.current) setUpdaterBusy(false);
    }
  };

  const handleOneClickPullAndUpdate = async () => {
    if (!targetRepo || !backendOnline) {
      setUpdaterError(!targetRepo ? "请先填写 GitHub 发布仓库" : "本地引擎未连接");
      return;
    }
    setUpdaterBusy(true);
    setUpdaterError("");
    try {
      let current = updaterStatus;
      if (targetRepo !== settings.githubUpdateRepo) {
        await onSaveSettings({
          githubUpdateRepo: targetRepo, autoUpdateCheck: officialUpdate && autoCheck,
          autoUpdateDownload: officialUpdate && autoDownload
        });
        setRepoInput(targetRepo);
      }
      if (current.state !== "downloaded" || current.repo !== targetRepo) {
        setUpdaterFeedback("正在检查最新发布记录…");
        current = await checkGithubUpdate(targetRepo, appVersion);
        if (!mountedRef.current) return;
        onUpdaterStatusChange(current);
        if (current.error) throw new Error(current.error);
        if (!current.updateAvailable && current.state !== "downloaded") {
          setUpdaterFeedback(`当前 v${current.currentVersion} 已是最新正式版，无需重复更新。`);
          return;
        }
      }
      if (current.state !== "downloaded" || !current.sha256Verified) {
        setUpdaterFeedback("正在下载安装包并核验 SHA-256…");
        current = await downloadGithubUpdate(appVersion);
        if (!mountedRef.current) return;
        onUpdaterStatusChange(current);
        let guard = 0;
        while (current.state === "downloading" && guard < 900) {
          await new Promise(r => setTimeout(r, 320));
          const polled = await fetchUpdaterStatus(appVersion);
          if (!mountedRef.current) return;
          if (polled) {
            current = polled;
            onUpdaterStatusChange(polled);
          }
          guard += 1;
        }
        if (current.state !== "downloaded" || !current.sha256Verified) {
          throw new Error(current.error || "安装包 SHA-256 核验未通过");
        }
      }
      if (current.repo.toLowerCase() !== targetRepo.toLowerCase()) {
        throw new Error("更新来源已变化，请重新检查。");
      }
      if (!officialUpdate) {
        setUpdaterFeedback("已手动下载。文件哈希与该仓库提供的清单一致，请独立核实来源。");
        return;
      }
      setUpdaterFeedback("正在复核安装包并准备更新…");
      const installRes = await installGithubUpdate();
      if (!mountedRef.current) return;
      setUpdaterFeedback(installRes.message);
      if (installRes.shouldQuitApp) {
        setTimeout(() => requestNativeQuitForUpdate(), 450);
      }
    } catch (err) {
      if (!mountedRef.current) return;
      setUpdaterError(err instanceof Error ? err.message : "一键更新失败");
      setUpdaterFeedback("");
    } finally {
      if (mountedRef.current) setUpdaterBusy(false);
    }
  };

  const stateBadge = (() => {
    switch (matchesRepo ? updaterStatus.state : "idle") {
      case "up_to_date":
        return { label: "已是最新", cls: "bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)] border-[var(--pv-verified-fg)]" };
      case "available":
        return { label: `发现新版 v${updaterStatus.latestVersion}`, cls: "bg-[var(--pv-award-bg)] text-[var(--pv-award-fg)] border-[var(--pv-award-border)]" };
      case "downloading":
        return { label: `拉取中 ${updaterStatus.progress}%`, cls: "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)] border-[var(--pv-primary)]" };
      case "downloaded":
        return { label: officialUpdate ? "安装包已核验就绪" : "文件已下载", cls: "bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)] border-[var(--pv-verified-fg)]" };
      case "error":
        return { label: "更新检查异常", cls: "bg-[var(--pv-surface)] text-[var(--pv-stale-fg)] border-[var(--pv-stale-fg)]" };
      default:
        return { label: "待检查更新", cls: "bg-[var(--pv-surface)] text-[var(--pv-text-muted)] border-[var(--pv-border)]" };
    }
  })();

  const groups = [
    { id: "sources", label: "信源状态", icon: IconShield },
    { id: "content", label: "每日内容与范围语言", icon: IconBook },
    { id: "models", label: "AI 模型与本地部署", icon: IconCpu },
    { id: "schedules", label: "定时与链接补录", icon: IconClock },
    { id: "obsidian", label: "Obsidian 知识库", icon: IconFolder },
    { id: "updater", label: isTrial ? "版本信息" : "GitHub 自动更新", icon: IconGithub }
  ] as const;
  const current = activeTab === "manual" ? "schedules" : activeTab;

  return (
    <dialog
      ref={dialog}
      className="m-auto h-[min(43rem,92dvh)] w-[min(62rem,96vw)] rounded-2xl bg-[var(--pv-surface)] text-[var(--pv-text)] border border-[var(--pv-border)] overflow-hidden backdrop:bg-black/40"
      aria-label="设置与信源状态"
      aria-modal="true"
      onCancel={event => { event.preventDefault(); onClose(); }}
      onClick={event => { if (event.target === event.currentTarget) onClose(); }}
    >
      <div className="h-full flex flex-col">
        <header className="shrink-0 px-3 md:px-5 py-2.5 border-b border-[var(--pv-border)] flex items-center justify-between gap-2">
          <h2 className="text-base font-semibold">设置</h2>
          <select
            aria-label="设置分类"
            className="md:hidden executive-input min-w-0"
            value={current}
            onChange={event => setActiveTab(event.target.value as SettingsModalTab)}
          >
            {groups.map(group => <option key={group.id} value={group.id}>{group.label}</option>)}
          </select>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭设置窗口"
            title="关闭设置 (Esc)"
            className="p-2 rounded-lg text-[var(--pv-text-muted)] hover:bg-[var(--pv-surface-subtle)] shrink-0"
          >
            <IconClose />
          </button>
        </header>
        <div className="flex min-h-0 flex-1">
          <nav aria-label="设置分类" className="hidden md:block shrink-0 w-48 bg-[var(--pv-bg-elevated)] border-r border-[var(--pv-border)] p-3 space-y-1 overflow-y-auto">
            {groups.map(({ id, icon: Icon, label }) => (
              <button
                type="button"
                key={id}
                aria-current={current === id ? "page" : undefined}
                onClick={() => setActiveTab(id)}
                className={`flex w-full items-center gap-2 text-left px-2.5 py-2.5 rounded-lg text-[13px] ${
                  current === id
                    ? "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)] font-semibold"
                    : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface-subtle)]"
                }`}
              >
                <Icon className="w-4 h-4 shrink-0" />
                <span>
                  {label}
                  {id === "updater" && !isTrial && updaterStatus.updateAvailable && (
                    <span className="block mono text-xs text-[var(--pv-award-fg)]">新版 v{updaterStatus.latestVersion}</span>
                  )}
                </span>
              </button>
            ))}
          </nav>
          <div key={activeTab} className="min-w-0 flex-1 p-3 md:p-5 overflow-y-auto overscroll-contain text-xs space-y-4 [overflow-wrap:anywhere] [&_input]:min-w-0 [&_select]:max-w-full scroll-pb-20">
          {formError && <p role="alert" className="sticky top-0 z-10 p-3 text-sm bg-[var(--pv-stale-bg)] text-[var(--pv-stale-fg)] rounded-lg">{formError}</p>}
          {activeTab === "sources" && (
            <div className="space-y-5">
              <section className="space-y-3" aria-label="本机连接">
                <div className="flex items-center justify-between flex-wrap gap-2">
                  <div>
                    <h3 className="text-base font-semibold">本机连接</h3>
                    <p className="mt-1 text-[var(--pv-text-secondary)]">ProofVault {appVersion} · {connectionLabel || (backendOnline ? "在线" : "离线核验模式")}{typeof libraryCount === "number" && libraryCount > 0 && ` · 实时库 ${libraryCount} 项`}</p>
                  </div>
                  {theme && onChangeTheme && <label className="flex flex-wrap items-center gap-2">
                    外观
                    <select className="executive-input" value={theme} onChange={event => onChangeTheme(event.target.value as ThemeId)}>
                      {THEME_OPTIONS.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
                    </select>
                  </label>}
                </div>
                <div className="flex flex-wrap gap-2">
                  {onRefreshConnection && <button type="button" className="executive-button" onClick={() => void onRefreshConnection()}>重新检查连接</button>}
                  {onOpenRunAudit && <button type="button" className="executive-button" onClick={onOpenRunAudit}>打开运行审计记录</button>}
                </div>
              </section>
              <div className="flex items-center justify-between gap-2 border-t border-[var(--pv-border)] pt-4">
                <h3 className="text-base font-semibold">信源状态</h3>
                <button type="button" className="executive-button" onClick={() => {
                  jumpToFeeds.current = true;
                  setActiveTab("content");
                }}>管理订阅源</button>
              </div>
              {backendOnline && sources && <div className="[&_section]:lg:grid-cols-2 [&_section>div]:border-b [&_section>div]:pb-3 [&_section>div]:border-[var(--pv-border)]">
                <ResearchSourceDiagnostics sources={sources} />
              </div>}
              {!backendOnline && <p role="status">连接本地引擎后可查看信源状态。</p>}
              {!sources && backendOnline && <p role="status">{checkingSources ? "正在读取信源状态…" : "暂未读取到信源状态。"}</p>}
            </div>
          )}
          {activeTab === "content" ? (
            <div className="space-y-3" onChange={() => setContentSavedMsg("")}>
              <h3 className="text-base font-semibold">每日内容偏好</h3>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <label className="font-semibold">
                  采集范围
                  <select className="executive-input mt-1.5 w-full" value={regionScope} onChange={e => setRegionScope(e.target.value as RegionScope)}>
                    <option value="all">国内与海外</option>
                    <option value="cn">仅国内</option>
                    <option value="global">仅海外</option>
                  </select>
                </label>
                <label className="font-semibold">
                  输出语言
                  <select className="executive-input mt-1.5 w-full" value={outputLang} onChange={e => setOutputLang(e.target.value as OutputLanguage)}>
                    <option value="zh">中文</option>
                    <option value="en">英文</option>
                    <option value="original">保留原语言</option>
                  </select>
                </label>
                <label className="font-semibold">
                  单次更新上限
                  <select className="executive-input mt-1.5 w-full" value={updateSize} onChange={e => setUpdateSize(Number(e.target.value))}>
                    {![10, 18, 28].includes(updateSize) && <option value={updateSize}>{updateSize} 篇</option>}
                    <option value={10}>10 篇</option>
                    <option value={18}>18 篇</option>
                    <option value={28}>28 篇</option>
                  </select>
                </label>
              </div>

              <fieldset>
                <legend className="font-semibold">内容板块 <span className="text-[var(--pv-text-muted)] font-normal">（至少选一项）</span></legend>
                <div className="mt-2 flex flex-wrap gap-x-5 gap-y-2">
                  {([
                    ["papers", "前沿论文与版本迭代"], ["awards", "国内外比赛获奖"], ["github", "GitHub 开源项目"]
                  ] as const).map(([id, title]) => (
                    <label key={id} className="flex gap-2 items-center py-1">
                      <input type="checkbox" className="w-4 h-4 accent-[var(--pv-primary)]" checked={sections.includes(id)}
                        disabled={sections.length === 1 && sections[0] === id} onChange={() => toggleSectionEnabled(id)} />
                      {title}
                    </label>
                  ))}
                </div>
              </fieldset>

              <div className="border-y border-[var(--pv-border)] py-3 space-y-3">
                <label className="flex items-center gap-2">
                  <input type="checkbox" className="w-4 h-4 accent-[var(--pv-primary)]" checked={confirmBefore} onChange={e => setConfirmBefore(e.target.checked)} />
                  更新前确认范围和关键词
                </label>
                <label className="flex items-center gap-2">
                  <input type="checkbox" className="w-4 h-4 accent-[var(--pv-primary)]" checked={auditExpanded} onChange={e => setAuditExpanded(e.target.checked)} />
                  打开日报时展开运行与爬取记录
                </label>
              </div>

              <div className="flex flex-wrap gap-2 items-center justify-between">
                <span role="status" className="text-[var(--pv-verified-fg)] font-semibold">{contentSavedMsg}</span>
                <button
                  type="button"
                  onClick={() => saveForm(async () => {
                    await onSaveSettings({
                      defaultRegionScope: regionScope,
                      defaultUpdateMaxItems: updateSize,
                      outputLanguage: outputLang,
                      enabledSections: sections,
                      confirmBeforeUpdate: confirmBefore,
                      auditDefaultExpanded: auditExpanded
                    });
                    setContentSavedMsg("每日内容偏好已保存。");
                  })}
                  className="px-4 py-2 rounded-xl bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold"
                >
                  保存每日内容偏好
                </button>
              </div>
              <div className="p-3 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-2">
                <label htmlFor="research-feed-urls" className="block text-sm font-bold text-[var(--pv-text)]">投研公开订阅源</label>
                <p id="research-feed-help" className="text-[var(--pv-text-muted)]">
                  每行一个公开地址。合并预设会保留自定义地址。留空并保存会停用订阅。
                </p>
                <textarea
                  ref={feedField}
                  id="research-feed-urls"
                  aria-describedby="research-feed-help"
                  className="w-full rounded-lg border border-[var(--pv-border)] bg-[var(--pv-surface)] px-3 py-2 text-[var(--pv-text)]"
                  rows={3}
                  value={feedInput}
                  onChange={event => {
                    setFeedSavedMsg("");
                    setFeedInput(event.target.value);
                  }}
                />
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span role="status" className="font-semibold text-[var(--pv-verified-fg)]">{feedSavedMsg}</span>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      className="px-3 py-2 rounded-xl border border-[var(--pv-border)] text-[var(--pv-text)]"
                      onClick={() => saveForm(async () => {
                        const current = feedInput.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
                        const merged = [...new Set([...current, ...settings.researchFeedDefaults])];
                        await onSaveSettings({ researchFeedUrls: merged });
                        setFeedInput(merged.join("\n"));
                        setFeedSavedMsg("已合并最新默认源并保留当前地址。");
                      })}
                    >
                      合并最新预设
                    </button>
                    <button
                      type="button"
                      className="px-3 py-2 rounded-xl border border-[var(--pv-border)] text-[var(--pv-text)]"
                      onClick={() => saveForm(async () => {
                        await onSaveSettings({ researchFeedUrls: null });
                        setFeedInput(settings.researchFeedDefaults.join("\n"));
                        setFeedSavedMsg("已恢复内置订阅源。");
                      })}
                    >
                      恢复默认
                    </button>
                    <button
                      type="button"
                      className="px-3 py-2 rounded-xl bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold"
                      onClick={() => saveForm(async () => {
                        await onSaveSettings({ researchFeedUrls: [...new Set(feedInput.split(/\r?\n/).map(line => line.trim()).filter(Boolean))] });
                        setFeedSavedMsg("订阅源已保存。");
                      })}
                    >
                      保存订阅源
                    </button>
                  </div>
                </div>
              </div>
            </div>
          ) : null}

          {/* ================================================================
              TAB 2: AI 模型自由选择、多版本官方定价与自动切换、本地部署模型
             ================================================================ */}
          {activeTab === "models" ? (
            <div className="space-y-3" onChange={() => setModelsSavedMsg("")}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-base font-semibold">模型与网络</h3>
                <label className="flex items-center gap-2">
                  <input type="checkbox" className="w-4 h-4 accent-[var(--pv-primary)]"
                    checked={autoTryVersions} onChange={e => setAutoTryVersions(e.target.checked)} />
                  限流或权限不足时尝试备用版本
                </label>
              </div>
              <select
                aria-label="模型选择"
                value={aiMode}
                onChange={e => setAiMode(e.target.value as AiProviderMode)}
                className="executive-input w-full font-semibold"
              >
                <option value="deepseek_only">仅 DeepSeek</option>
                <option value="google_only">仅 Google Gemini</option>
                <option value="local_only">仅本地模型</option>
                <option value="deepseek_primary">优先 DeepSeek，备用 Gemini</option>
                <option value="google_primary">优先 Gemini，备用 DeepSeek</option>
                <option value="local_primary">优先本地模型，备用云端模型</option>
                <option value="rules_only">仅用本地规则，不调用模型</option>
              </select>
              <p className="text-[var(--pv-text-secondary)]">
                先确认接口地址，再填写密钥。更改协议、主机或端口后，留空保存会清除该接口的旧密钥。仅改路径会保留旧密钥。
              </p>

              <section className="p-3 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-bold text-[var(--pv-text)]">DeepSeek</h3>
                  <span className="mono text-[var(--pv-text-muted)]">
                    {settings.hasDeepseekApiKey ? settings.deepseekApiKeyMasked : "未填密钥"}
                  </span>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 pt-1">
                  <label className="space-y-1">
                    <span className="text-[var(--pv-text-secondary)] font-medium">DeepSeek 模型 ID</span>
                    <input
                      type="text"
                      value={dsModel}
                      onChange={e => setDsModel(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                    {deepseekModelLabel(dsBaseUrl, dsModel) !== dsModel && (
                      <span className="block text-[var(--pv-text-muted)]">官方接口实际使用 {deepseekModelLabel(dsBaseUrl, dsModel)}</span>
                    )}
                  </label>
                  <label className="space-y-1">
                    <span className="text-[var(--pv-text-secondary)] font-medium">DeepSeek 接口地址</span>
                    <input
                      type="text"
                      value={dsBaseUrl}
                      onChange={e => setDsBaseUrl(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-[var(--pv-text-secondary)] font-medium">DeepSeek API Key</span>
                    <input
                      type="password"
                      value={dsKey}
                      onChange={e => setDsKey(e.target.value)}
                      placeholder="确认接口后输入密钥"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                </div>
                {modelOptions("deepseek")}
              </section>

              <section className="p-3 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-bold text-[var(--pv-text)]">Google Gemini</h3>
                  <span className="mono text-[var(--pv-text-muted)]">
                    {settings.hasGoogleApiKey ? settings.googleApiKeyMasked : "未填密钥"}
                  </span>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 pt-1">
                  <label className="space-y-1">
                    <span className="text-[var(--pv-text-secondary)] font-medium">Gemini 模型 ID</span>
                    <input
                      type="text"
                      value={ggModel}
                      onChange={e => setGgModel(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-[var(--pv-text-secondary)] font-medium">Google 接口地址</span>
                    <input
                      type="text"
                      value={ggBaseUrl}
                      onChange={e => setGgBaseUrl(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-[var(--pv-text-secondary)] font-medium">Google AI Studio API Key</span>
                    <input
                      type="password"
                      value={ggKey}
                      onChange={e => setGgKey(e.target.value)}
                      placeholder="确认接口后输入密钥"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                </div>
                {modelOptions("google")}
              </section>

              {/* Local Deployed Models (Ollama / LM Studio / vLLM) */}
              <div className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-bold text-[var(--pv-text)]">
                      本地模型
                    </h3>
                    <p className="text-[var(--pv-text-muted)]">
                      {settings.hasLocalLlmApiKey ? "已保存密钥 " + settings.localLlmApiKeyMasked : "可连接本机或局域网中的模型服务。"}
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={probing}
                    onClick={async () => {
                      setProbing(true);
                      setProbeMsg("");
                      const res = await probeLocalLlmModels(localBaseUrl);
                      setProbing(false);
                      if (res.online && res.models.length > 0) {
                        setProbedModels(res.models);
                        if (!res.models.includes(localModel)) {
                          setLocalModel(res.models[0]);
                        }
                        setProbeMsg(`已检测到 ${res.models.length} 个本机可用模型`);
                      } else if (res.online) {
                        setProbeMsg("本地服务已连接，但尚未拉取模型（例如可执行 ollama pull qwen3:8b）");
                      } else {
                        setProbeMsg(res.detail || "未检测到运行中的本地模型服务");
                      }
                    }}
                    className="px-3 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] font-semibold text-[var(--pv-text)] hover:bg-[var(--pv-surface-subtle)] inline-flex items-center gap-1.5"
                  >
                    <IconRefresh />
                    <span>{probing ? "正在探测…" : "探测本机已装模型"}</span>
                  </button>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {LOCAL_LLM_PRESETS.map(preset => (
                    <button
                      key={preset.id}
                      type="button"
                      onClick={() => {
                        setLocalBaseUrl(preset.baseUrl);
                        setLocalModel(preset.suggestedModels[0]);
                      }}
                      className={`px-2.5 py-1 rounded-lg border font-semibold ${
                        localBaseUrl === preset.baseUrl
                          ? "bg-[var(--pv-primary-soft)] border-[var(--pv-primary)] text-[var(--pv-primary-soft-fg)]"
                          : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
                      }`}
                    >
                      {preset.name}
                    </button>
                  ))}
                </div>

                {probedModels.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[var(--pv-text-muted)]">本机已安装：</span>
                    {probedModels.map(m => (
                      <button
                        key={m}
                        type="button"
                        onClick={() => {
                          setLocalModel(m);
                          setAiMode("local_only");
                        }}
                        className={`px-2.5 py-0.5 rounded border mono ${
                          localModel === m
                            ? "bg-[var(--pv-verified-bg)] border-[var(--pv-verified-fg)] text-[var(--pv-verified-fg)] font-bold"
                            : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text)]"
                        }`}
                      >
                        {m}
                      </button>
                    ))}
                  </div>
                ) : null}

                {probeMsg ? <div className="text-[var(--pv-text-secondary)]">{probeMsg}</div> : null}

                <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                  <label className="space-y-1">
                    <span className="text-[var(--pv-text-secondary)] font-medium">本地接口地址 (OpenAI 兼容)</span>
                    <input
                      type="text"
                      value={localBaseUrl}
                      onChange={e => setLocalBaseUrl(e.target.value)}
                      placeholder="http://127.0.0.1:11434/v1"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-[var(--pv-text-secondary)] font-medium">本地模型名称</span>
                    <input
                      type="text"
                      value={localModel}
                      onChange={e => setLocalModel(e.target.value)}
                      placeholder="qwen3:8b / deepseek-r1:14b"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-[var(--pv-text-secondary)] font-medium">本地鉴权密钥（Ollama 可留空）</span>
                    <input
                      type="password"
                      value={localKey}
                      onChange={e => setLocalKey(e.target.value)}
                      placeholder="免密钥可留空"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                </div>
              </div>

              {/* Network Proxy & Optional GitHub Token */}
              <div className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] grid grid-cols-1 md:grid-cols-2 gap-3">
                <label className="space-y-1">
                  <span className="font-semibold text-[var(--pv-text)]">
                    GitHub Token（可选 · {settings.hasGithubToken ? settings.githubTokenMasked : "使用公开配额"}）
                  </span>
                  <input
                    type="password"
                    value={ghToken}
                    onChange={e => setGhToken(e.target.value)}
                    placeholder="填写 Token 可提升请求配额"
                    className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                  />
                </label>
                <label className="space-y-1">
                  <span className="font-semibold text-[var(--pv-text)]">出站代理（选填，留空直连）</span>
                  <input
                    type="text"
                    value={proxyUrl}
                    onChange={e => setProxyUrl(e.target.value)}
                    placeholder="例如 http://127.0.0.1:7897（留空直连）"
                    className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                  />
                </label>
              </div>

              <div className="sticky -bottom-3 md:-bottom-5 flex flex-wrap items-center justify-between py-3 gap-2 border-t border-[var(--pv-border)] bg-[var(--pv-surface)]">
                <span role="status" className="text-[var(--pv-text-muted)]">
                  {modelsSavedMsg ? (
                    <span className="text-[var(--pv-verified-fg)] font-semibold">{modelsSavedMsg}</span>
                  ) : backendOnline ? (
                    `本地引擎已连接 ${describeActiveEngineHost()}`
                  ) : (
                    "离线预览模式"
                  )}
                </span>
                <button
                  type="button"
                  onClick={() => saveForm(async () => {
                    await onSaveSettings({
                      aiProviderMode: aiMode,
                      autoTryModelVersions: autoTryVersions,
                      deepseekBaseUrl: dsBaseUrl.trim(),
                      deepseekModel: dsModel.trim(),
                      deepseekCandidateModels: dsCandidates,
                      deepseekApiKey: dsKey || undefined,
                      googleBaseUrl: ggBaseUrl.trim(),
                      googleModel: ggModel.trim(),
                      googleCandidateModels: ggCandidates,
                      googleApiKey: ggKey || undefined,
                      localLlmBaseUrl: localBaseUrl.trim(),
                      localLlmModel: localModel.trim(),
                      localLlmApiKey: localKey || undefined,
                      githubToken: ghToken || undefined,
                      outboundProxy: proxyUrl.trim(),
                      enableCnSources: cnOn,
                      enableGlobalSources: globalOn
                    });
                    setDsKey("");
                    setGgKey("");
                    setLocalKey("");
                    setGhToken("");
                    setModelsSavedMsg("模型与网络配置已保存。");
                  })}
                  className="px-4 py-2 rounded-xl bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold"
                >
                  保存模型与网络配置
                </button>
              </div>
            </div>
          ) : null}

          {/* ================================================================
              TAB 3: Obsidian 知识库连接与自动整理归档
             ================================================================ */}
          {activeTab === "obsidian" ? (
            <div className="space-y-4">
              <div className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-3.5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="space-y-1">
                    <h3 className="text-sm font-bold text-[var(--pv-text)]">Obsidian 同步</h3>
                    <p className="text-[var(--pv-text-muted)] leading-relaxed">
                      开启后，新日报和各板块的 Markdown 文件会自动写入知识库并更新索引。
                    </p>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={obsEnabled}
                    onClick={() => setObsEnabled(v => !v)}
                    className={`px-3.5 py-1.5 rounded-lg border font-semibold shrink-0 ${
                      obsEnabled
                        ? "bg-[var(--pv-verified-bg)] border-[var(--pv-verified-fg)] text-[var(--pv-verified-fg)]"
                        : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-muted)]"
                    }`}
                  >
                    {obsEnabled ? "自动同步：已开启" : "自动同步：已关闭"}
                  </button>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
                  <label className="sm:col-span-2 block space-y-1">
                    <span className="font-semibold text-[var(--pv-text)]">本地知识库路径</span>
                    <div className="flex items-center gap-2">
                      <input
                        type="text"
                        value={obsVaultPath}
                        onChange={e => setObsVaultPath(e.target.value)}
                        placeholder="例如 /Users/您的用户名/Documents/ObsidianVault"
                        className="flex-1 px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                      />
                      {canNativePickDirectory() ? (
                        <button
                          type="button"
                          onClick={async () => {
                            const picked = await requestNativeChooseDirectory(obsVaultPath);
                            if (picked) setObsVaultPath(picked);
                          }}
                          className="px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] font-semibold text-[var(--pv-text)] hover:bg-[var(--pv-surface-subtle)] shrink-0"
                        >
                          选择文件夹…
                        </button>
                      ) : null}
                    </div>
                  </label>

                  <label className="block space-y-1">
                    <span className="font-semibold text-[var(--pv-text)]">归档子文件夹</span>
                    <input
                      type="text"
                      value={obsSubfolder}
                      onChange={e => setObsSubfolder(e.target.value)}
                      placeholder="ProofVault"
                      className="w-full px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                </div>

                <details className="space-y-1 mono text-[var(--pv-text-secondary)]">
                  <summary className="cursor-pointer font-sans font-semibold text-[var(--pv-link)]">查看归档目录示例</summary>
                  <div>{obsDestination || `<ObsidianVault>/${obsSubfolder || "ProofVault"}`}/</div>
                  <div>00_ProofVault知识库总索引.md</div>
                  <div>每日内容/2026-12/2026-12-10.md</div>
                  <div>论文迭代/2026-12-10_论文更新.md</div>
                  <div>比赛获奖/2026-12-10_比赛获奖.md</div>
                  <div>GitHub开源/2026-12-10_GitHub开源.md</div>
                </details>

                {obsMsg ? (
                  <div className="p-2.5 rounded-lg bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)] font-semibold">
                    {obsMsg}
                  </div>
                ) : null}
                {obsError ? (
                  <div className="p-2.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-stale-fg)] text-[var(--pv-stale-fg)] font-semibold">
                    {obsError}
                  </div>
                ) : null}

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <div className="flex items-center gap-2">
                    {obsDestination ? (
                      <a
                        href={obsOpenUri}
                        className="px-3 py-2 rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border)] font-semibold text-[var(--pv-link)] hover:underline inline-flex items-center gap-1"
                      >
                        <span>在 Obsidian 中打开知识库</span>
                        <IconExternal />
                      </a>
                    ) : null}
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => saveForm(async () => {
                        setObsError("");
                        await onSaveSettings({
                          obsidianEnabled: obsEnabled,
                          obsidianVaultPath: obsVaultPath.trim(),
                          obsidianSubfolder: obsSubfolder.trim() || "ProofVault"
                        });
                        setObsMsg("Obsidian 知识库连接设置已保存！");
                      })}
                      className="px-3.5 py-2 rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] font-semibold text-[var(--pv-text)]"
                    >
                      保存路径与开关
                    </button>

                    <button
                      type="button"
                      disabled={obsBusy || !obsVaultPath.trim()}
                      onClick={async () => {
                        setObsBusy(true);
                        setObsError("");
                        setObsMsg("");
                        try {
                          await onSaveSettings({
                            obsidianEnabled: obsEnabled,
                            obsidianVaultPath: obsVaultPath.trim(),
                            obsidianSubfolder: obsSubfolder.trim() || "ProofVault"
                          });
                          const res = await syncObsidianVault({
                            vaultPath: obsVaultPath.trim(),
                            subfolder: obsSubfolder.trim() || "ProofVault"
                          });
                          setLastSync({ destination: obsDestination, uri: res.obsidianUri });
                          setObsMsg(`已成功同步 ${res.syncedFilesCount} 份 .md 笔记与双链索引至 ${res.targetDir}`);
                        } catch (err) {
                          setObsError(err instanceof Error ? err.message : "同步至 Obsidian 失败");
                        } finally {
                          setObsBusy(false);
                        }
                      }}
                      className="px-4 py-2 rounded-xl bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold inline-flex items-center gap-1.5 disabled:opacity-50"
                    >
                      <IconFolder className="w-3.5 h-3.5" />
                      <span>{obsBusy ? "正在同步笔记…" : "立即同步至 Obsidian"}</span>
                    </button>
                  </div>
                </div>
              </div>
            </div>
          ) : null}

          {/* ================================================================
              TAB 4: 定时自动追踪与手工链接补录
             ================================================================ */}
          {activeTab === "schedules" || activeTab === "manual" ? (
            <div className="space-y-4">
              <div className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-3">
                <h3 className="text-sm font-bold text-[var(--pv-text)]">定时采集</h3>
                <p className="text-xs leading-5 text-[var(--pv-text-secondary)]">
                  关闭窗口后仍可采集。请保持 Mac 应用或 Windows 启动终端运行。退出或休眠期间暂停，重启后补跑每条规则最近一次逾期采集和到期盯盘。
                </p>
                <div className="space-y-2">
                  {schedules.map(rule => (
                    <div
                      key={rule.id}
                      className="p-3 rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border)] flex flex-wrap items-center justify-between gap-2"
                    >
                      <div>
                        <div className="font-bold text-[var(--pv-text)]">{rule.name}</div>
                        <div className="mono text-[var(--pv-text-muted)]">
                          Cron {rule.cronExpr} · 上次启动 {rule.lastRunAt || "待运行"} · 下次 {rule.nextRunAt || "已暂停"}
                        </div>
                        <div className="text-xs text-[var(--pv-text-secondary)]">
                          上次成功 {rule.lastSuccessAt ? new Date(rule.lastSuccessAt).toLocaleString("zh-CN") : "尚未记录"}
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          disabled={scheduleBusy || !backendOnline}
                          onClick={() => changeRule(() => onRunScheduleNow(rule), "本次规则执行已完成。")}
                          className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] font-semibold text-[var(--pv-link)]"
                        >
                          立即执行
                        </button>
                        <button
                          type="button"
                          disabled={scheduleBusy || !backendOnline}
                          onClick={() => changeRule(() => onToggleSchedule(rule.id, !rule.enabled), "规则状态已保存。")}
                          className={`px-3 py-1.5 rounded-lg font-semibold ${
                            rule.enabled
                              ? "bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)]"
                              : "bg-[var(--pv-surface-subtle)] text-[var(--pv-text-muted)]"
                          }`}
                        >
                          {rule.enabled ? "已开启" : "已暂停"}
                        </button>
                      </div>
                    </div>
                  ))}
                </div>

                <p role="status">{scheduleBusy ? "正在执行，请稍候…" : scheduleMessage}</p>
                <p className="font-semibold">新增规则 <span className="font-normal text-[var(--pv-text-muted)]">· 名称、范围与 Cron 时间表达式</span></p>
                <div className="grid grid-cols-1 sm:grid-cols-4 gap-2">
                  <input
                    type="text"
                    aria-label="定时规则名称"
                    value={schedName}
                    onChange={e => setSchedName(e.target.value)}
                    placeholder="定时任务名称"
                    className="sm:col-span-2 px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)]"
                  />
                  <select
                    aria-label="定时采集范围"
                    value={schedRegion}
                    onChange={e => setSchedRegion(e.target.value as RegionScope)}
                    className="px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)]"
                  >
                    <option value="all">全球范围</option>
                    <option value="cn">仅国内</option>
                    <option value="global">仅海外</option>
                  </select>
                  <div className="flex items-center gap-1.5">
                    <input
                      type="text"
                      aria-label="Cron 表达式"
                      value={schedCron}
                      onChange={e => setSchedCron(e.target.value)}
                      className="w-full px-2.5 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                    <button
                      type="button"
                      disabled={scheduleBusy || !backendOnline || !schedName.trim() || !schedCron.trim()}
                      onClick={() => {
                        if (!schedName.trim()) return;
                        changeRule(() => onAddSchedule({
                          name: schedName.trim(),
                          region: schedRegion,
                          topics: [],
                          cronExpr: schedCron.trim()
                        }), "定时规则已保存。");
                      }}
                      className="px-3 py-2 rounded-lg bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold shrink-0"
                    >
                      新增
                    </button>
                  </div>
                </div>
              </div>

              <div className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-3">
                <h3 className="text-sm font-bold text-[var(--pv-text)]">补录论文、赛事或 GitHub 链接</h3>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <input
                    type="url"
                    aria-label="主链接"
                    value={manualUrl}
                    onChange={e => setManualUrl(e.target.value)}
                    placeholder="粘贴原文或仓库链接"
                    className="sm:col-span-2 px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                  />
                  <input
                    type="url"
                    aria-label="补充印证链接"
                    value={extraUrl}
                    onChange={e => setExtraUrl(e.target.value)}
                    placeholder="补充印证链接（选填）"
                    className="px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                  />
                  <div className="flex items-center gap-2">
                    <select
                      aria-label="链接分区"
                      value={manualRegion}
                      onChange={e => setManualRegion(e.target.value as "auto" | "cn" | "global")}
                      className="px-2.5 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)]"
                    >
                      <option value="auto">自动分区</option>
                      <option value="cn">国内</option>
                      <option value="global">海外</option>
                    </select>
                    <input
                      type="text"
                      aria-label="所属分类"
                      value={manualTopic}
                      onChange={e => setManualTopic(e.target.value)}
                      placeholder="所属分类"
                      className="flex-1 px-2.5 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)]"
                    />
                  </div>
                </div>
                {manualMsg ? <div className="text-[var(--pv-text-secondary)]">{manualMsg}</div> : null}
                <div className="flex justify-end">
                  <button
                    type="button"
                    disabled={manualLoading || !manualUrl.trim()}
                    onClick={async () => {
                      setManualLoading(true);
                      setManualMsg("");
                      try {
                        await onManualSubmit({
                          url: manualUrl.trim(),
                          extraUrls: extraUrl.trim() ? [extraUrl.trim()] : [],
                          region: manualRegion,
                          topic: manualTopic.trim() || "精选内容"
                        });
                        setManualMsg("已核验并写入今日 .md 内容！");
                        setManualUrl("");
                        setExtraUrl("");
                      } catch (err) {
                        setManualMsg(err instanceof Error ? err.message : "提交失败");
                      } finally {
                        setManualLoading(false);
                      }
                    }}
                    className="px-4 py-2 rounded-xl bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold disabled:opacity-50"
                  >
                    {manualLoading ? "正在抓取核验…" : "核验并加入今日内容"}
                  </button>
                </div>
              </div>
            </div>
          ) : null}

          {/* ================================================================
              TAB 5: GitHub 自动拉取更新
             ================================================================ */}
          {activeTab === "updater" && isTrial && (
            <section className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-2">
              <h3 className="text-sm font-bold text-[var(--pv-text)]">ProofVault {appVersion} 试用版</h3>
              <p className="text-[var(--pv-text-secondary)]">试用期间暂停 GitHub 软件更新。转为正式版或提高版本号，均需你确认。</p>
            </section>
          )}
          {activeTab === "updater" && !isTrial ? (
            <div className="space-y-4">
              <div className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-3.5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1.5">
                    <div className="flex items-center gap-2 flex-wrap">
                      <h3 className="text-sm font-bold text-[var(--pv-text)]">软件更新</h3>
                      <span className={`px-2 py-0.5 rounded border mono tabular ${stateBadge.cls}`}>
                        {stateBadge.label}
                      </span>
                      {matchesRepo && updaterStatus.sha256Verified ? (
                        <span className="px-2 py-0.5 rounded bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)] font-semibold inline-flex items-center gap-1">
                          <IconShield className="w-3.5 h-3.5" />
                          SHA-256 已核验
                        </span>
                      ) : null}
                    </div>
                    <div className="text-[var(--pv-text-secondary)] mono tabular flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span>当前版本：v{updaterStatus.currentVersion || appVersion}</span>
                      <span>最新发版：{matchesRepo ? updaterStatus.releaseTag || `v${updaterStatus.latestVersion || appVersion}` : "待检查"}</span>
                      <span>最近检查：{(matchesRepo && updaterStatus.lastCheckedAt) || "尚未检查"}</span>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 flex-wrap">
                    <button
                      type="button"
                      disabled={updaterBusy || updaterStatus.state === "downloading"}
                      onClick={handleCheckLatest}
                      className="px-3 py-2 rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] text-[var(--pv-text)] font-semibold inline-flex items-center gap-1.5 disabled:opacity-50"
                    >
                      <IconRefresh />
                      <span>检查最新发版</span>
                    </button>
                    <button
                      type="button"
                      disabled={updaterBusy || updaterStatus.state === "downloading"}
                      onClick={handleOneClickPullAndUpdate}
                      className="px-4 py-2 rounded-xl bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold inline-flex items-center gap-1.5 disabled:opacity-50"
                    >
                      {officialUpdate && matchesRepo && updaterStatus.state === "downloaded" && updaterStatus.sha256Verified ? (
                        <>
                          <IconCheck />
                          <span>立即安装并重启</span>
                        </>
                      ) : (
                        <>
                          <IconDownload />
                          <span>
                            {updaterStatus.state === "downloading"
                              ? `正在拉取 (${updaterStatus.progress}%)…`
                              : officialUpdate ? "一键拉取并更新" : "仅手动下载"}
                          </span>
                        </>
                      )}
                    </button>
                  </div>
                </div>

                {targetRepo && !officialUpdate && (
                  <p role="alert" className="text-sm text-[var(--pv-stale-fg)]">
                    非官方仓库仅支持手动检查和下载。SHA-256 只能核对文件与该仓库的清单是否一致，请独立核实发布者身份。
                    官方仓库为 {DEFAULT_GITHUB_UPDATE_REPO}。
                  </p>
                )}
                {matchesRepo && (updaterStatus.state === "downloading" || updaterStatus.state === "downloaded") ? (
                  <div className="p-3 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] space-y-1.5">
                    <div className="flex items-center justify-between mono tabular">
                      <span>{updaterStatus.assetName || "ProofVault 安装包"}</span>
                      <span>
                        {formatBytes(updaterStatus.downloadedBytes)} / {formatBytes(updaterStatus.totalBytes)} ·{" "}
                        {updaterStatus.progress}%
                      </span>
                    </div>
                    {!officialUpdate && updaterStatus.downloadedPath && (
                      <p className="break-all select-text">下载位置 {updaterStatus.downloadedPath}</p>
                    )}
                    <div className="h-2 rounded-full bg-[var(--pv-surface-subtle)] overflow-hidden">
                      <div
                        className="h-full bg-[var(--pv-primary)] transition-all"
                        style={{ width: `${Math.max(4, updaterStatus.progress)}%` }}
                      />
                    </div>
                  </div>
                ) : null}

                {updaterFeedback || (matchesRepo && officialUpdate && updaterStatus.message) ? (
                  <div className="p-2.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)]">
                    {updaterFeedback || updaterStatus.message}
                  </div>
                ) : null}
                {updaterError || (matchesRepo && updaterStatus.error) ? (
                  <div className="p-2.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-stale-fg)] text-[var(--pv-stale-fg)] font-medium">
                    {updaterError || updaterStatus.error}
                  </div>
                ) : null}
              </div>

              <div className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-3">
                <div className="flex flex-col sm:flex-row items-stretch sm:items-end gap-2.5">
                  <label className="flex-1 block space-y-1">
                    <span className="font-semibold text-[var(--pv-text)]">GitHub 发布仓库</span>
                    <input
                      type="text"
                      value={repoInput}
                      disabled={updaterBusy || updaterStatus.state === "downloading"}
                      onChange={e => {
                        setRepoInput(e.target.value);
                        setUpdaterFeedback("");
                        setUpdaterError("");
                      }}
                      placeholder="例如 suiyisuixing/ProofVault"
                      className="w-full px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                  <button
                    type="button"
                    onClick={() => saveForm(async () => {
                      const normalized = normalizeRepoPreview(repoInput);
                      await onSaveSettings({
                        githubUpdateRepo: normalized,
                        autoUpdateCheck: officialUpdate && autoCheck,
                        autoUpdateDownload: officialUpdate && autoDownload,
                        githubLeaderboardAutoMinutes: boardAutoMin
                      });
                      setRepoInput(normalized);
                      setUpdaterFeedback("更新仓库与开关已保存！");
                    })}
                    className="px-4 py-2 rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] font-semibold text-[var(--pv-text)]"
                  >
                    保存仓库
                  </button>
                </div>

                <div className="p-3 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] flex items-center justify-between gap-3">
                  <div>
                    <div className="font-bold text-[var(--pv-text)]">自动检查更新</div>
                    <div className="text-[var(--pv-text-muted)]">启动时和运行期间每 6 小时检查一次。</div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-label="自动检查更新"
                    disabled={!officialUpdate || updaterBusy}
                    aria-checked={officialUpdate && autoCheck}
                    onClick={() => handleToggleAutoCheck(!autoCheck)}
                    className={`px-3.5 py-1.5 rounded-lg border font-semibold shrink-0 ${
                      officialUpdate && autoCheck
                        ? "bg-[var(--pv-verified-bg)] border-[var(--pv-verified-fg)] text-[var(--pv-verified-fg)]"
                        : "bg-[var(--pv-surface-subtle)] border-[var(--pv-border)] text-[var(--pv-text-muted)]"
                    }`}
                  >
                    {officialUpdate && autoCheck ? "已开启" : "已关闭"}
                  </button>
                </div>

                <div className="p-3 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] flex items-center justify-between gap-3">
                  <div>
                    <div className="font-bold text-[var(--pv-text)]">后台自动下载</div>
                    <div className="text-[var(--pv-text-muted)]">下载并核验更新包，安装前由你确认。</div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-label="后台自动下载"
                    disabled={!officialUpdate || updaterBusy}
                    aria-checked={officialUpdate && autoDownload}
                    onClick={() => handleToggleAutoDownload(!autoDownload)}
                    className={`px-3.5 py-1.5 rounded-lg border font-semibold shrink-0 ${
                      officialUpdate && autoDownload
                        ? "bg-[var(--pv-verified-bg)] border-[var(--pv-verified-fg)] text-[var(--pv-verified-fg)]"
                        : "bg-[var(--pv-surface-subtle)] border-[var(--pv-border)] text-[var(--pv-text-muted)]"
                    }`}
                  >
                    {officialUpdate && autoDownload ? "已开启" : "已关闭"}
                  </button>
                </div>
              </div>
            </div>
          ) : null}
          {activeTab === "updater" && (
            <p className="mb-3 text-[var(--pv-text-muted)] break-all">
              构建标识 <code className="mono">{buildId || (backendOnline ? "旧版未提供" : "引擎未连接")}</code>
            </p>
          )}
          </div>
        </div>
      </div>
    </dialog>
  );
};
