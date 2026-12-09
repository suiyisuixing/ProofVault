import React, { useEffect, useRef, useState } from "react";
import {
  AiProviderMode,
  AutoRefreshMinutes,
  RegionScope,
  ScheduleRule,
  SettingsModalTab,
  SettingsUpdatePayload,
  SystemSettingsView,
  UpdaterStatus
} from "../types/intelligence";
import {
  checkGithubUpdate,
  describeActiveEngineHost,
  downloadGithubUpdate,
  fetchUpdaterStatus,
  installGithubUpdate,
  requestNativeQuitForUpdate
} from "../services/apiClient";
import {
  IconCheck,
  IconClock,
  IconClose,
  IconDownload,
  IconExternal,
  IconGithub,
  IconPlus,
  IconRefresh,
  IconSettings,
  IconShield
} from "./Icons";

interface Props {
  openTab: SettingsModalTab | null;
  onClose: () => void;
  backendOnline: boolean;
  appVersion: string;
  schedules: ScheduleRule[];
  onToggleSchedule: (id: string, enabled: boolean) => void;
  onAddSchedule: (rule: { name: string; region: RegionScope; topics: string[]; cronExpr: string }) => void;
  onRunScheduleNow: (rule: ScheduleRule) => void;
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
  const match = trimmed.match(/^https?:\/\/github\.com\/([^/\s]+\/[^/\s?#]+)$/i);
  return match ? match[1] : trimmed;
}

export const SettingsAndManualModal: React.FC<Props> = ({
  openTab,
  onClose,
  backendOnline,
  appVersion,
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
  const [activeTab, setActiveTab] = useState<SettingsModalTab>(openTab || "schedules");

  // Schedule form state
  const [schedName, setSchedName] = useState("每日 12:30 AI Agent 获奖与开源新星增量追踪");
  const [schedRegion, setSchedRegion] = useState<RegionScope>("all");
  const [schedCron, setSchedCron] = useState("30 12 * * *");

  // Manual URL form state
  const [manualUrl, setManualUrl] = useState("");
  const [extraUrl, setExtraUrl] = useState("");
  const [manualRegion, setManualRegion] = useState<"auto" | "cn" | "global">("auto");
  const [manualTopic, setManualTopic] = useState("RAG / 证据核验");
  const [manualLoading, setManualLoading] = useState(false);
  const [manualMsg, setManualMsg] = useState("");

  // Dual AI Engine (DeepSeek + Google Gemini) & Network Settings form state
  const [aiMode, setAiMode] = useState<AiProviderMode>(settings.aiProviderMode);
  const [dsBaseUrl, setDsBaseUrl] = useState(settings.deepseekBaseUrl);
  const [dsModel, setDsModel] = useState(settings.deepseekModel);
  const [dsKey, setDsKey] = useState("");

  const [ggBaseUrl, setGgBaseUrl] = useState(settings.googleBaseUrl);
  const [ggModel, setGgModel] = useState(settings.googleModel);
  const [ggKey, setGgKey] = useState("");

  const [ghToken, setGhToken] = useState("");
  const [proxyUrl, setProxyUrl] = useState(settings.outboundProxy);
  const [cnOn, setCnOn] = useState(settings.enableCnSources);
  const [globalOn, setGlobalOn] = useState(settings.enableGlobalSources);
  const [settingsSavedMsg, setSettingsSavedMsg] = useState("");

  // GitHub Auto-Updater form & runtime state
  const [repoInput, setRepoInput] = useState(settings.githubUpdateRepo);
  const [autoCheck, setAutoCheck] = useState(settings.autoUpdateCheck);
  const [autoDownload, setAutoDownload] = useState(settings.autoUpdateDownload);
  const [boardAutoMin, setBoardAutoMin] = useState<AutoRefreshMinutes>(settings.githubLeaderboardAutoMinutes);
  const [updaterBusy, setUpdaterBusy] = useState(false);
  const [updaterFeedback, setUpdaterFeedback] = useState("");
  const [updaterError, setUpdaterError] = useState("");
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (openTab) setActiveTab(openTab);
  }, [openTab]);

  useEffect(() => {
    setAiMode(settings.aiProviderMode);
    setDsBaseUrl(settings.deepseekBaseUrl);
    setDsModel(settings.deepseekModel);
    setGgBaseUrl(settings.googleBaseUrl);
    setGgModel(settings.googleModel);
    setProxyUrl(settings.outboundProxy);
    setCnOn(settings.enableCnSources);
    setGlobalOn(settings.enableGlobalSources);
    setRepoInput(settings.githubUpdateRepo);
    setAutoCheck(settings.autoUpdateCheck);
    setAutoDownload(settings.autoUpdateDownload);
    setBoardAutoMin(settings.githubLeaderboardAutoMinutes);
  }, [settings]);

  // Poll updater status automatically while background download or check is active
  useEffect(() => {
    if (!openTab || !backendOnline) return;
    if (updaterStatus.state !== "downloading" && updaterStatus.state !== "checking") return;
    const timer = setInterval(async () => {
      const next = await fetchUpdaterStatus(appVersion);
      if (next && mountedRef.current) {
        onUpdaterStatusChange(next);
      }
    }, 320);
    return () => clearInterval(timer);
  }, [openTab, backendOnline, updaterStatus.state, appVersion, onUpdaterStatusChange]);

  if (!openTab) return null;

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
      setUpdaterFeedback(nextVal ? "已开启自动检查 GitHub 最新版本（启动时及每 6 小时自动检测）" : "已切换为手动检查更新模式");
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
      setUpdaterFeedback(
        nextVal
          ? "已开启后台自动拉取安装包（检测到新版后将自动下载并核验 SHA-256）"
          : "已关闭后台自动下载，保留手动点击拉取"
      );
    } catch (err) {
      setUpdaterError(err instanceof Error ? err.message : "保存自动拉取开关失败");
    }
  };

  const handleSaveUpdaterConfig = async () => {
    setUpdaterError("");
    setUpdaterFeedback("");
    const normalized = normalizeRepoPreview(repoInput);
    try {
      await onSaveSettings({
        githubUpdateRepo: normalized,
        autoUpdateCheck: autoCheck,
        autoUpdateDownload: autoDownload,
        githubLeaderboardAutoMinutes: boardAutoMin
      });
      setRepoInput(normalized);
      onUpdaterStatusChange({
        ...updaterStatus,
        repo: normalized,
        autoUpdateCheck: autoCheck,
        autoUpdateDownload: autoDownload,
        releaseUrl: normalized ? `https://github.com/${normalized}/releases` : ""
      });
      setUpdaterFeedback("GitHub 自动更新仓库与开关配置已保存！");
    } catch (err) {
      setUpdaterError(err instanceof Error ? err.message : "保存仓库配置失败");
    }
  };

  const handleCheckLatest = async () => {
    const targetRepo = normalizeRepoPreview(repoInput);
    if (!targetRepo) {
      setUpdaterError("请先输入 GitHub 发布仓库（例如 owner/ProofVault 或完整 GitHub 仓库链接）");
      return;
    }
    if (!backendOnline) {
      setUpdaterError("当前内置引擎尚未连接，请待本地引擎就绪后再检查 GitHub 最新发版。");
      return;
    }
    setUpdaterBusy(true);
    setUpdaterError("");
    setUpdaterFeedback("正在向 GitHub Releases 查询最新正式版本…");
    try {
      await onSaveSettings({
        githubUpdateRepo: targetRepo,
        autoUpdateCheck: autoCheck,
        autoUpdateDownload: autoDownload
      });
      setRepoInput(targetRepo);
      const checked = await checkGithubUpdate(targetRepo, appVersion);
      if (!mountedRef.current) return;
      onUpdaterStatusChange(checked);
      if (checked.error) {
        setUpdaterError(checked.error);
        setUpdaterFeedback("");
      } else if (checked.updateAvailable) {
        setUpdaterFeedback(
          `发现新版本 v${checked.latestVersion}（当前 v${checked.currentVersion}），点击右侧「一键拉取并更新」即可直接升级。`
        );
      } else {
        setUpdaterFeedback(`当前版本 v${checked.currentVersion} 已是 GitHub 最新正式版。`);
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
    const targetRepo = normalizeRepoPreview(repoInput);
    if (!targetRepo) {
      setUpdaterError("请先填写 GitHub 发布仓库（例如 owner/ProofVault），再执行一键拉取更新。");
      return;
    }
    if (!backendOnline) {
      setUpdaterError("当前内置引擎未连接，无法执行自动拉取与安装。");
      return;
    }

    setUpdaterBusy(true);
    setUpdaterError("");
    try {
      let current = updaterStatus;
      if (targetRepo !== settings.githubUpdateRepo) {
        await onSaveSettings({
          githubUpdateRepo: targetRepo,
          autoUpdateCheck: autoCheck,
          autoUpdateDownload: autoDownload
        });
        setRepoInput(targetRepo);
      }

      // Step 1: Ensure latest release metadata is checked
      if (current.state !== "downloaded" || current.repo !== targetRepo) {
        setUpdaterFeedback("第 1/3 步：正在从 GitHub 获取最新 Release 元数据与校验清单…");
        current = await checkGithubUpdate(targetRepo, appVersion);
        if (!mountedRef.current) return;
        onUpdaterStatusChange(current);
        if (current.error) {
          throw new Error(current.error);
        }
        if (!current.updateAvailable && current.state !== "downloaded") {
          setUpdaterFeedback(`当前运行版本 v${current.currentVersion} 已是最新正式版，无需更新。`);
          return;
        }
      }

      // Step 2: Stream download & verify SHA256SUMS.txt if not already verified on disk
      if (current.state !== "downloaded" || !current.sha256Verified) {
        setUpdaterFeedback("第 2/3 步：正在从 GitHub 拉取最新安装包并核验 SHA-256 指纹…");
        current = await downloadGithubUpdate(appVersion);
        if (!mountedRef.current) return;
        onUpdaterStatusChange(current);

        let guardTicks = 0;
        while (current.state === "downloading" && guardTicks < 900) {
          await new Promise(resolve => setTimeout(resolve, 320));
          const polled = await fetchUpdaterStatus(appVersion);
          if (!mountedRef.current) return;
          if (polled) {
            current = polled;
            onUpdaterStatusChange(polled);
          }
          guardTicks += 1;
        }

        if (current.state === "error" || current.error) {
          throw new Error(current.error || "安装包下载或 SHA-256 校验未通过");
        }
        if (current.state !== "downloaded" || !current.sha256Verified) {
          throw new Error("更新包尚未完成 SHA-256 完整性校验，已中止安装");
        }
      }

      // Step 3: Trigger atomic self-replace or official .pkg installer
      setUpdaterFeedback("第 3/3 步：SHA-256 核验通过，正在执行本地签名验证并应用更新…");
      const installRes = await installGithubUpdate();
      if (!mountedRef.current) return;
      setUpdaterFeedback(installRes.message);
      if (installRes.shouldQuitApp) {
        setTimeout(() => {
          requestNativeQuitForUpdate();
        }, 450);
      }
    } catch (err) {
      if (!mountedRef.current) return;
      setUpdaterError(err instanceof Error ? err.message : "一键拉取更新失败");
      setUpdaterFeedback("");
    } finally {
      if (mountedRef.current) setUpdaterBusy(false);
    }
  };

  const stateBadge = (() => {
    switch (updaterStatus.state) {
      case "checking":
        return { label: "正在检查 GitHub…", cls: "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)] border-[var(--pv-primary)]" };
      case "up_to_date":
        return { label: "已是最新版本", cls: "bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)] border-[var(--pv-verified-fg)]" };
      case "available":
        return { label: `发现新版 v${updaterStatus.latestVersion}`, cls: "bg-[var(--pv-award-bg)] text-[var(--pv-award-fg)] border-[var(--pv-award-border)]" };
      case "downloading":
        return { label: `正在拉取 ${updaterStatus.progress}%`, cls: "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)] border-[var(--pv-primary)]" };
      case "downloaded":
        return { label: "安装包已核验就绪", cls: "bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)] border-[var(--pv-verified-fg)]" };
      case "installing":
        return { label: "正在替换升级…", cls: "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)] border-[var(--pv-primary)]" };
      case "error":
        return { label: "检查或拉取异常", cls: "bg-[var(--pv-surface)] text-[var(--pv-danger-fg)] border-[var(--pv-danger-fg)]" };
      default:
        return { label: settings.githubUpdateRepo ? "待检查更新" : "待配置 GitHub 仓库", cls: "bg-[var(--pv-surface)] text-[var(--pv-text-muted)] border-[var(--pv-border)]" };
    }
  })();

  return (
    <div
      className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
    >
      <div
        className="w-full max-w-3xl rounded-2xl bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] overflow-hidden"
        onClick={e => e.stopPropagation()}
      >
        <header className="px-5 py-3.5 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 flex-wrap">
            <button
              type="button"
              onClick={() => setActiveTab("schedules")}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold inline-flex items-center gap-1.5 ${
                activeTab === "schedules"
                  ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                  : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface-subtle)]"
              }`}
            >
              <IconClock />
              日常定时追踪规则
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("manual")}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold inline-flex items-center gap-1.5 ${
                activeTab === "manual"
                  ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                  : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface-subtle)]"
              }`}
            >
              <IconPlus />
              手工链接补录核验
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("settings")}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold inline-flex items-center gap-1.5 ${
                activeTab === "settings"
                  ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                  : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface-subtle)]"
              }`}
            >
              <IconSettings />
              双引擎与网络设置
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("updater")}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold inline-flex items-center gap-1.5 ${
                activeTab === "updater"
                  ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                  : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface-subtle)]"
              }`}
            >
              <IconGithub />
              <span>GitHub 自动更新</span>
              {updaterStatus.updateAvailable ? (
                <span className="px-1.5 py-0.5 rounded bg-[var(--pv-award-bg)] border border-[var(--pv-award-border)] text-[var(--pv-award-fg)] mono tabular text-[11px] leading-none">
                  v{updaterStatus.latestVersion}
                </span>
              ) : null}
            </button>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="关闭窗口"
            className="p-1.5 rounded-lg text-[var(--pv-text-muted)] hover:text-[var(--pv-text)] shrink-0"
          >
            <IconClose />
          </button>
        </header>

        <div className="p-5 max-h-[78vh] overflow-y-auto text-xs space-y-4">
          {activeTab === "schedules" ? (
            <>
              <div className="space-y-2.5">
                {schedules.map(rule => (
                  <div
                    key={rule.id}
                    className="p-3.5 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] flex flex-wrap items-center justify-between gap-3"
                  >
                    <div className="space-y-1">
                      <div className="flex items-center gap-2">
                        <span className="font-bold text-sm text-[var(--pv-text)]">{rule.name}</span>
                        <span className="px-2 py-0.5 rounded bg-[var(--pv-surface)] border border-[var(--pv-border)] mono">
                          {rule.region === "all" ? "全球双线" : rule.region === "cn" ? "仅国内 CN" : "仅海外 Global"}
                        </span>
                      </div>
                      <div className="text-[var(--pv-text-muted)] mono">
                        Cron: {rule.cronExpr} · 上次执行: {rule.lastRunAt || "尚未执行"} · 下次预计: {rule.nextRunAt || "待调度器触发"}
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => onRunScheduleNow(rule)}
                        className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] font-semibold text-[var(--pv-link)] hover:bg-[var(--pv-surface-subtle)]"
                      >
                        立即巡航一次
                      </button>
                      <button
                        type="button"
                        onClick={() => onToggleSchedule(rule.id, !rule.enabled)}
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

              <div className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-3">
                <h3 className="text-sm font-bold text-[var(--pv-text)]">新增定时追踪雷达</h3>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                  <input
                    type="text"
                    value={schedName}
                    onChange={e => setSchedName(e.target.value)}
                    placeholder="规则名称"
                    className="sm:col-span-2 px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)]"
                  />
                  <select
                    value={schedRegion}
                    onChange={e => setSchedRegion(e.target.value as RegionScope)}
                    className="px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text)]"
                  >
                    <option value="all">全球双线联合</option>
                    <option value="cn">仅国内信源 CN</option>
                    <option value="global">仅海外信源 Global</option>
                  </select>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <input
                    type="text"
                    value={schedCron}
                    onChange={e => setSchedCron(e.target.value)}
                    placeholder="五字段 Cron 表达式，如 30 8 * * *"
                    className="w-56 px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                  />
                  <button
                    type="button"
                    onClick={() => {
                      if (!schedName.trim()) return;
                      onAddSchedule({
                        name: schedName.trim(),
                        region: schedRegion,
                        topics: ["全部课题"],
                        cronExpr: schedCron.trim() || "30 8 * * *"
                      });
                    }}
                    className="px-4 py-2 rounded-lg bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold"
                  >
                    保存定时规则
                  </button>
                </div>
              </div>
            </>
          ) : null}

          {activeTab === "manual" ? (
            <div className="space-y-3">
              <p className="text-[var(--pv-text-secondary)] leading-relaxed">
                直接粘贴任意比赛获奖公告网页、带页码的 `.pdf#page=N` 公示链接或 GitHub/Gitee 仓库网址。后端会真实请求校验 HTTP 200 存活并截取原文证据快照入库（404 或反爬验证页会被自动拦截拒收）。
              </p>
              <div className="space-y-2.5">
                <label className="block space-y-1">
                  <span className="font-semibold text-[var(--pv-text)]">主来源 URL（必填，真实 http/https 网址）</span>
                  <input
                    type="url"
                    value={manualUrl}
                    onChange={e => setManualUrl(e.target.value)}
                    placeholder="https://github.com/psf/requests 或赛事获奖公示页 URL"
                    className="w-full px-3 py-2 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="font-semibold text-[var(--pv-text)]">交叉佐证 URL（选填，如对应的赛事公示或报道链接）</span>
                  <input
                    type="url"
                    value={extraUrl}
                    onChange={e => setExtraUrl(e.target.value)}
                    placeholder="https://devpost.com/software/..."
                    className="w-full px-3 py-2 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                  />
                </label>

                <div className="grid grid-cols-2 gap-3">
                  <label className="block space-y-1">
                    <span className="font-semibold text-[var(--pv-text)]">归属信源区</span>
                    <select
                      value={manualRegion}
                      onChange={e => setManualRegion(e.target.value as "auto" | "cn" | "global")}
                      className="w-full px-3 py-2 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text)]"
                    >
                      <option value="auto">自动识别域名分区</option>
                      <option value="cn">国内信源 CN</option>
                      <option value="global">海外信源 Global</option>
                    </select>
                  </label>
                  <label className="block space-y-1">
                    <span className="font-semibold text-[var(--pv-text)]">课题分类</span>
                    <input
                      type="text"
                      value={manualTopic}
                      onChange={e => setManualTopic(e.target.value)}
                      className="w-full px-3 py-2 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text)]"
                    />
                  </label>
                </div>
              </div>

              {manualMsg ? (
                <div className="p-2.5 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)]">
                  {manualMsg}
                </div>
              ) : null}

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
                        topic: manualTopic.trim() || "其他课题"
                      });
                      setManualMsg("链接核验通过，原文快照与指标已成功入库！");
                      setManualUrl("");
                      setExtraUrl("");
                    } catch (err) {
                      setManualMsg(err instanceof Error ? err.message : "提交失败");
                    } finally {
                      setManualLoading(false);
                    }
                  }}
                  className="px-4 py-2 rounded-lg bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold disabled:opacity-50"
                >
                  {manualLoading ? "正在核验抓取..." : "立即抓取核验并入库"}
                </button>
              </div>
            </div>
          ) : null}

          {activeTab === "settings" ? (
            <div className="space-y-4">
              {/* Quick GitHub Auto-Update Strip inside General Settings */}
              <div className="p-3.5 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] flex flex-wrap items-center justify-between gap-3">
                <div className="space-y-1 min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-sm font-bold text-[var(--pv-text)] inline-flex items-center gap-1.5">
                      <IconGithub className="w-4 h-4" />
                      软件 GitHub 自动拉取更新
                    </span>
                    <span className="px-2 py-0.5 rounded bg-[var(--pv-surface)] border border-[var(--pv-border)] mono tabular text-[var(--pv-text-secondary)]">
                      当前 v{updaterStatus.currentVersion || appVersion}
                    </span>
                    <span className={`px-2 py-0.5 rounded border mono tabular ${stateBadge.cls}`}>
                      {stateBadge.label}
                    </span>
                  </div>
                  <p className="text-[var(--pv-text-muted)]">
                    {settings.githubUpdateRepo
                      ? `已绑定仓库 ${settings.githubUpdateRepo} · ${autoCheck ? "自动检查已开启" : "当前为手动点击更新"}`
                      : "绑定 GitHub 仓库后可一键拉取最新安装包，或手动开启后台自动检测更新"}
                  </p>
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={autoCheck}
                    onClick={() => handleToggleAutoCheck(!autoCheck)}
                    className={`px-3 py-1.5 rounded-lg border font-semibold transition-colors ${
                      autoCheck
                        ? "bg-[var(--pv-verified-bg)] border-[var(--pv-verified-fg)] text-[var(--pv-verified-fg)]"
                        : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
                    }`}
                  >
                    {autoCheck ? "自动更新：已开启" : "自动更新：已关闭"}
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveTab("updater")}
                    className="px-3 py-1.5 rounded-lg bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold inline-flex items-center gap-1.5"
                  >
                    <IconRefresh />
                    <span>{updaterStatus.updateAvailable ? "立即一键更新" : "打开更新面板"}</span>
                  </button>
                </div>
              </div>

              {/* Primary-Backup AI Routing Strategy */}
              <div className="p-3.5 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-2">
                <label className="block space-y-1">
                  <span className="text-sm font-bold text-[var(--pv-text)]">
                    AI 原文锚点抽取 · 主备引擎路由策略（DeepSeek × Google Gemini）
                  </span>
                  <select
                    value={aiMode}
                    onChange={e => setAiMode(e.target.value as AiProviderMode)}
                    className="w-full px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] text-[var(--pv-text)] font-semibold"
                  >
                    <option value="deepseek_primary">
                      优先 DeepSeek API · 超时/限流自动无缝切换 Google Gemini（推荐主备容灾）
                    </option>
                    <option value="google_primary">
                      优先 Google Gemini API · 超时/限流自动无缝切换 DeepSeek（主备容灾）
                    </option>
                    <option value="deepseek_only">仅使用 DeepSeek API（异常时自动降级本地零 Token 规则抽取）</option>
                    <option value="google_only">仅使用 Google Gemini API（异常时自动降级本地零 Token 规则抽取）</option>
                    <option value="rules_only">纯本地确定性规则抽取（零 Token 消耗，不调用任何大模型）</option>
                  </select>
                </label>
                <p className="text-[var(--pv-text-muted)] leading-relaxed">
                  无论由 DeepSeek 还是 Google Gemini 抽取出的获奖级别与量化数字，入库前均须通过后端的<strong>原文快照逐字命中核验闸门</strong>，任何原文中不存在的数字会被自动剥离。所有密钥均以本地 0600 权限加密保护，前端仅显示掩码。
                </p>
              </div>

              {/* Dual Provider Cards Side-by-Side */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
                {/* DeepSeek Card */}
                <div className="p-3.5 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-2.5">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-bold text-[var(--pv-text)]">DeepSeek API</h3>
                    <span
                      className={`px-2 py-0.5 rounded mono text-xs ${
                        settings.hasDeepseekApiKey
                          ? "bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)]"
                          : "bg-[var(--pv-surface)] text-[var(--pv-text-muted)] border border-[var(--pv-border)]"
                      }`}
                    >
                      {settings.hasDeepseekApiKey ? settings.deepseekApiKeyMasked : "未配置密钥"}
                    </span>
                  </div>

                  <label className="block space-y-1">
                    <span className="font-medium text-[var(--pv-text-secondary)]">接口地址 (Base URL)</span>
                    <input
                      type="text"
                      value={dsBaseUrl}
                      onChange={e => setDsBaseUrl(e.target.value)}
                      placeholder="https://api.deepseek.com/v1"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>

                  <label className="block space-y-1">
                    <span className="font-medium text-[var(--pv-text-secondary)]">模型 (Model)</span>
                    <input
                      type="text"
                      value={dsModel}
                      onChange={e => setDsModel(e.target.value)}
                      placeholder="deepseek-flash / deepseek-v4-pro"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                    <div className="flex flex-wrap items-center gap-1 pt-0.5">
                      {(["deepseek-flash", "deepseek-v4-pro", "deepseek-chat"] as const).map(preset => (
                        <button
                          key={preset}
                          type="button"
                          onClick={() => setDsModel(preset)}
                          className={`px-2 py-0.5 rounded border mono text-xs transition-colors ${
                            dsModel === preset
                              ? "bg-[var(--pv-primary-soft)] border-[var(--pv-primary)] text-[var(--pv-primary-soft-fg)] font-semibold"
                              : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
                          }`}
                        >
                          {preset === "deepseek-flash" ? "deepseek-flash (官方推荐)" : preset}
                        </button>
                      ))}
                    </div>
                  </label>

                  <label className="block space-y-1">
                    <span className="font-medium text-[var(--pv-text-secondary)]">DeepSeek API Key</span>
                    <input
                      type="password"
                      value={dsKey}
                      onChange={e => setDsKey(e.target.value)}
                      placeholder="sk-...（留空保持已存密钥不变）"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                </div>

                {/* Google Gemini Card */}
                <div className="p-3.5 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-2.5">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-bold text-[var(--pv-text)]">Google Gemini API</h3>
                    <span
                      className={`px-2 py-0.5 rounded mono text-xs ${
                        settings.hasGoogleApiKey
                          ? "bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)]"
                          : "bg-[var(--pv-surface)] text-[var(--pv-text-muted)] border border-[var(--pv-border)]"
                      }`}
                    >
                      {settings.hasGoogleApiKey ? settings.googleApiKeyMasked : "未配置密钥"}
                    </span>
                  </div>

                  <label className="block space-y-1">
                    <span className="font-medium text-[var(--pv-text-secondary)]">Google 接口地址</span>
                    <input
                      type="text"
                      value={ggBaseUrl}
                      onChange={e => setGgBaseUrl(e.target.value)}
                      placeholder="https://generativelanguage.googleapis.com"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>

                  <label className="block space-y-1">
                    <span className="font-medium text-[var(--pv-text-secondary)]">Gemini 模型 (Model)</span>
                    <input
                      type="text"
                      value={ggModel}
                      onChange={e => setGgModel(e.target.value)}
                      placeholder="gemini-3.5-flash-lite / gemini-2.5-flash"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                    <div className="flex flex-wrap items-center gap-1 pt-0.5">
                      {(["gemini-3.5-flash-lite", "gemini-2.5-flash"] as const).map(preset => (
                        <button
                          key={preset}
                          type="button"
                          onClick={() => setGgModel(preset)}
                          className={`px-2 py-0.5 rounded border mono text-xs transition-colors ${
                            ggModel === preset
                              ? "bg-[var(--pv-primary-soft)] border-[var(--pv-primary)] text-[var(--pv-primary-soft-fg)] font-semibold"
                              : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
                          }`}
                        >
                          {preset === "gemini-3.5-flash-lite" ? "gemini-3.5-flash-lite (官方现行)" : preset}
                        </button>
                      ))}
                    </div>
                  </label>

                  <label className="block space-y-1">
                    <span className="font-medium text-[var(--pv-text-secondary)]">Google AI Studio API Key</span>
                    <input
                      type="password"
                      value={ggKey}
                      onChange={e => setGgKey(e.target.value)}
                      placeholder="AIza...（留空保持已存密钥不变）"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                </div>
              </div>

              {/* GitHub Token & Outbound Proxy */}
              <div className="p-3.5 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-3">
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 items-end">
                  <label className="block space-y-1">
                    <span className="font-semibold text-[var(--pv-text)] block truncate">
                      GitHub Token（可选 · {settings.hasGithubToken ? settings.githubTokenMasked : "免鉴权公开配额"}）
                    </span>
                    <input
                      type="password"
                      value={ghToken}
                      onChange={e => setGhToken(e.target.value)}
                      placeholder="ghp_...（可提升至 5,000 次/小时，同时供自动更新复用）"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>

                  <label className="block space-y-1">
                    <span className="font-semibold text-[var(--pv-text)] block truncate">
                      本地出站代理（可选 · 解决 GitHub / Google 超时）
                    </span>
                    <input
                      type="text"
                      value={proxyUrl}
                      onChange={e => setProxyUrl(e.target.value)}
                      placeholder="例如 http://127.0.0.1:7890（留空则公网直连）"
                      className="w-full px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                </div>

                <div className="flex flex-wrap items-center gap-5 pt-1">
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <input type="checkbox" checked={cnOn} onChange={e => setCnOn(e.target.checked)} />
                    <span className="font-medium text-[var(--pv-text)]">启用国内赛事与社区通道（挑战杯/国创/计设/PDF/Gitee/B站）</span>
                  </label>
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <input type="checkbox" checked={globalOn} onChange={e => setGlobalOn(e.target.checked)} />
                    <span className="font-medium text-[var(--pv-text)]">启用海外技术与竞赛通道（GitHub/Devpost/Kaggle/arXiv/HN）</span>
                  </label>
                </div>
              </div>

              {settingsSavedMsg ? (
                <div className="text-[var(--pv-verified-fg)] font-semibold">{settingsSavedMsg}</div>
              ) : null}

              <div className="flex items-center justify-between pt-1">
                <span className="text-[var(--pv-text-muted)]">
                  后端引擎连接：
                  {backendOnline
                    ? `已连接 ${describeActiveEngineHost()}（配置实时落盘 0600 保护）`
                    : "离线（配置将在内置引擎启动后同步生效）"}
                </span>
                <button
                  type="button"
                  onClick={async () => {
                    await onSaveSettings({
                      githubToken: ghToken || undefined,
                      aiProviderMode: aiMode,
                      deepseekBaseUrl: dsBaseUrl,
                      deepseekModel: dsModel,
                      deepseekApiKey: dsKey || undefined,
                      googleBaseUrl: ggBaseUrl,
                      googleModel: ggModel,
                      googleApiKey: ggKey || undefined,
                      outboundProxy: proxyUrl.trim(),
                      enableCnSources: cnOn,
                      enableGlobalSources: globalOn,
                      githubUpdateRepo: repoInput.trim() ? normalizeRepoPreview(repoInput) : settings.githubUpdateRepo,
                      autoUpdateCheck: autoCheck,
                      autoUpdateDownload: autoDownload,
                      githubLeaderboardAutoMinutes: boardAutoMin
                    });
                    setGhToken("");
                    setDsKey("");
                    setGgKey("");
                    setSettingsSavedMsg("DeepSeek + Google 双引擎与自动更新配置已保存！");
                  }}
                  className="px-4 py-2 rounded-lg bg-[var(--pv-primary)] text-[var(--pv-primary-fg)] font-semibold"
                >
                  保存全部配置
                </button>
              </div>
            </div>
          ) : null}

          {activeTab === "updater" ? (
            <div className="space-y-4">
              {/* Card 1: Version Comparison & One-Click Update Console */}
              <div className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-3.5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1.5">
                    <div className="flex items-center gap-2 flex-wrap">
                      <h3 className="text-sm font-bold text-[var(--pv-text)]">
                        ProofVault 版本状态与一键拉取升级
                      </h3>
                      <span className={`px-2 py-0.5 rounded border mono tabular ${stateBadge.cls}`}>
                        {stateBadge.label}
                      </span>
                      {updaterStatus.sha256Verified ? (
                        <span className="px-2 py-0.5 rounded bg-[var(--pv-verified-bg)] text-[var(--pv-verified-fg)] font-semibold inline-flex items-center gap-1">
                          <IconShield className="w-3.5 h-3.5" />
                          SHA-256 已核验
                        </span>
                      ) : null}
                    </div>
                    <div className="text-[var(--pv-text-secondary)] mono tabular flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span>当前版本：v{updaterStatus.currentVersion || appVersion}</span>
                      <span>
                        GitHub 最新：
                        {updaterStatus.releaseTag || `v${updaterStatus.latestVersion || appVersion}`}
                      </span>
                      <span>最近检查：{updaterStatus.lastCheckedAt || "尚未检查"}</span>
                      <span>
                        安装模式：
                        {updaterStatus.installMode === "self_replace"
                          ? "原子自替换 .app 并自动重启"
                          : "唤起官方 .pkg 安装向导"}
                      </span>
                    </div>
                  </div>

                  <div className="flex items-center gap-2 flex-wrap">
                    <button
                      type="button"
                      disabled={updaterBusy || updaterStatus.state === "downloading"}
                      onClick={handleCheckLatest}
                      className="px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] text-[var(--pv-text)] font-semibold hover:bg-[var(--pv-surface-subtle)] inline-flex items-center gap-1.5 disabled:opacity-50"
                    >
                      <IconRefresh />
                      <span>检查最新发版</span>
                    </button>

                    <button
                      type="button"
                      disabled={updaterBusy || updaterStatus.state === "downloading"}
                      onClick={handleOneClickPullAndUpdate}
                      className="px-4 py-2 rounded-lg bg-[var(--pv-primary)] hover:bg-[var(--pv-primary-hover)] text-[var(--pv-primary-fg)] font-semibold inline-flex items-center gap-1.5 disabled:opacity-50 transition-colors"
                    >
                      {updaterStatus.state === "downloaded" && updaterStatus.sha256Verified ? (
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
                              : "一键拉取并更新"}
                          </span>
                        </>
                      )}
                    </button>
                  </div>
                </div>

                {/* Live Download & Verification Progress Bar */}
                {updaterStatus.state === "downloading" ||
                updaterStatus.state === "downloaded" ||
                updaterStatus.state === "installing" ? (
                  <div className="p-3 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] space-y-2">
                    <div className="flex items-center justify-between gap-2 mono tabular">
                      <span className="font-semibold text-[var(--pv-text)] truncate">
                        {updaterStatus.assetName || "ProofVault-macOS-arm64 安装包"}
                      </span>
                      <span className="text-[var(--pv-text-secondary)] shrink-0">
                        {formatBytes(updaterStatus.downloadedBytes)}
                        {updaterStatus.totalBytes > 0 ? ` / ${formatBytes(updaterStatus.totalBytes)}` : ""} ·{" "}
                        {updaterStatus.progress}%
                      </span>
                    </div>
                    <div className="h-2 rounded-full bg-[var(--pv-surface-subtle)] border border-[var(--pv-border)] overflow-hidden">
                      <div
                        className="h-full bg-[var(--pv-primary)] transition-all duration-200"
                        style={{ width: `${Math.max(4, updaterStatus.progress)}%` }}
                      />
                    </div>
                  </div>
                ) : null}

                {updaterFeedback || updaterStatus.message ? (
                  <div className="p-2.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)]">
                    {updaterFeedback || updaterStatus.message}
                  </div>
                ) : null}

                {updaterError || updaterStatus.error ? (
                  <div className="p-2.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-danger-fg)] text-[var(--pv-danger-fg)] font-medium">
                    {updaterError || updaterStatus.error}
                  </div>
                ) : null}
              </div>

              {/* Card 2: GitHub Release Repo & Manual Auto-Update Toggles */}
              <div className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-3.5">
                <div className="space-y-1">
                  <h3 className="text-sm font-bold text-[var(--pv-text)]">
                    GitHub 发布源与自动更新开关
                  </h3>
                  <p className="text-[var(--pv-text-muted)] leading-relaxed">
                    将新版本上传至 GitHub Releases（附带 <code className="mono">SHA256SUMS.txt</code> 与{" "}
                    <code className="mono">.dmg</code> / <code className="mono">.pkg</code>）后，软件会自动复用「双引擎与网络设置」中的可选 GitHub Token 与本地出站代理完成拉取、SHA-256 指纹比对与本地签名核验（全程 0 AI Token 消耗）。
                  </p>
                </div>

                <div className="flex flex-col sm:flex-row items-stretch sm:items-end gap-2.5">
                  <label className="flex-1 block space-y-1">
                    <span className="font-semibold text-[var(--pv-text)]">
                      GitHub 发布仓库（支持 <code className="mono">owner/repo</code> 或完整 GitHub 仓库 URL）
                    </span>
                    <input
                      type="text"
                      value={repoInput}
                      onChange={e => setRepoInput(e.target.value)}
                      placeholder="例如 suiyisuixing/ProofVault 或 https://github.com/suiyisuixing/ProofVault"
                      className="w-full px-3 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] mono text-[var(--pv-text)]"
                    />
                  </label>
                  <button
                    type="button"
                    onClick={handleSaveUpdaterConfig}
                    className="px-4 py-2 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] text-[var(--pv-text)] font-semibold hover:bg-[var(--pv-surface-subtle)] shrink-0"
                  >
                    保存仓库配置
                  </button>
                </div>

                <div className="space-y-2.5 pt-1">
                  {/* Manual Toggle 1: Auto Check Updates */}
                  <div className="p-3 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] flex items-center justify-between gap-3">
                    <div className="space-y-0.5">
                      <div className="font-bold text-[var(--pv-text)]">
                        开启自动检查 GitHub 最新版本
                      </div>
                      <div className="text-[var(--pv-text-muted)]">
                        开启后在软件启动时及后台每 6 小时自动检测新版本；关闭后仅在您手动点击按钮时检查。
                      </div>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={autoCheck}
                      onClick={() => handleToggleAutoCheck(!autoCheck)}
                      className={`px-3.5 py-1.5 rounded-lg border font-semibold shrink-0 transition-colors ${
                        autoCheck
                          ? "bg-[var(--pv-verified-bg)] border-[var(--pv-verified-fg)] text-[var(--pv-verified-fg)]"
                          : "bg-[var(--pv-surface-subtle)] border-[var(--pv-border)] text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
                      }`}
                    >
                      {autoCheck ? "已开启" : "已关闭"}
                    </button>
                  </div>

                  {/* Manual Toggle 2: Auto Background Pull */}
                  <div className="p-3 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] flex items-center justify-between gap-3">
                    <div className="space-y-0.5">
                      <div className="font-bold text-[var(--pv-text)]">
                        发现新版本后自动在后台拉取更新包
                      </div>
                      <div className="text-[var(--pv-text-muted)]">
                        自动下载最新 <code className="mono">.dmg</code> / <code className="mono">.pkg</code> 并预先完成{" "}
                        <code className="mono">SHA256SUMS.txt</code> 核验，就绪后点击一次即可直接完成安装。
                      </div>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={autoDownload}
                      onClick={() => handleToggleAutoDownload(!autoDownload)}
                      className={`px-3.5 py-1.5 rounded-lg border font-semibold shrink-0 transition-colors ${
                        autoDownload
                          ? "bg-[var(--pv-verified-bg)] border-[var(--pv-verified-fg)] text-[var(--pv-verified-fg)]"
                          : "bg-[var(--pv-surface-subtle)] border-[var(--pv-border)] text-[var(--pv-text-muted)] hover:text-[var(--pv-text)]"
                      }`}
                    >
                      {autoDownload ? "已开启" : "已关闭"}
                    </button>
                  </div>

                  {/* Unified GitHub Leaderboard Data Auto-Pull Interval */}
                  <div className="p-3 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] flex flex-wrap items-center justify-between gap-3">
                    <div className="space-y-0.5">
                      <div className="font-bold text-[var(--pv-text)]">
                        GitHub 实时排行榜数据自动拉取频率
                      </div>
                      <div className="text-[var(--pv-text-muted)]">
                        控制总星榜与星标飙升榜的后台静默同步频率（纯 GitHub 公开接口，0 AI Token 消耗）。
                      </div>
                    </div>
                    <select
                      aria-label="GitHub 榜单自动拉取频率"
                      value={boardAutoMin}
                      onChange={async e => {
                        const nextMin = Number(e.target.value) as AutoRefreshMinutes;
                        setBoardAutoMin(nextMin);
                        await onSaveSettings({ githubLeaderboardAutoMinutes: nextMin }).catch(() => null);
                      }}
                      className="px-3 py-1.5 rounded-lg bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] text-[var(--pv-text)] font-semibold"
                    >
                      <option value={0}>仅手动拉取（省流默认）</option>
                      <option value={15}>每 15 分钟自动拉取</option>
                      <option value={60}>每 1 小时自动拉取</option>
                      <option value={360}>每 6 小时自动拉取</option>
                      <option value={1440}>每日自动拉取一次</option>
                    </select>
                  </div>
                </div>
              </div>

              {/* Card 3: Latest Release Notes & Link */}
              {updaterStatus.releaseNotes || updaterStatus.releaseUrl ? (
                <div className="p-4 rounded-xl bg-[var(--pv-bg-elevated)] border border-[var(--pv-border)] space-y-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-bold text-[var(--pv-text)]">
                      发版说明{" "}
                      {updaterStatus.releaseTag ? (
                        <span className="mono tabular font-semibold text-[var(--pv-text-secondary)]">
                          ({updaterStatus.releaseTag}
                          {updaterStatus.publishedAt ? ` · ${updaterStatus.publishedAt}` : ""})
                        </span>
                      ) : null}
                    </h3>
                    {updaterStatus.releaseUrl ? (
                      <a
                        href={updaterStatus.releaseUrl}
                        target="_blank"
                        rel="noreferrer"
                        className="text-[var(--pv-link)] font-semibold hover:underline inline-flex items-center gap-1"
                      >
                        <span>打开 GitHub Release 页面</span>
                        <IconExternal />
                      </a>
                    ) : null}
                  </div>
                  {updaterStatus.releaseNotes ? (
                    <pre className="p-3 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] whitespace-pre-wrap font-sans leading-relaxed max-h-44 overflow-y-auto">
                      {updaterStatus.releaseNotes}
                    </pre>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
};
