import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AutoRefreshMinutes,
  CollectJobProgress,
  CollectionMode,
  IntelligenceRecord,
  RegionScope,
  ScheduleRule,
  SettingsModalTab,
  SystemSettingsView,
  ThemeId,
  UpdaterStatus,
  ViewLayout
} from "./types/intelligence";
import { DEFAULT_TOPICS, PREVIEW_RECORDS, PREVIEW_SCHEDULES } from "./data/previewRecords";
import { THEME_OPTIONS } from "./theme/themes";
import {
  checkBackendHealth,
  createDefaultUpdaterStatus,
  createManualProject,
  createScheduleRule,
  DEFAULT_GITHUB_UPDATE_REPO,
  exportRecordsFile,
  fetchProjects,
  fetchSchedules,
  fetchSettings,
  fetchUpdaterStatus,
  isNativeMacShell,
  patchProjectCuration,
  startCollectJob,
  toggleScheduleRule,
  updateSettings
} from "./services/apiClient";
import {
  IconAuditLog,
  IconCalendar,
  IconClock,
  IconClose,
  IconDownload,
  IconFolioLayout,
  IconLedgerLayout,
  IconPalette,
  IconPlus,
  IconRadar,
  IconRefresh,
  IconSearch,
  IconSettings,
  IconTarget,
  IconTrendUp,
  ProofVaultLogo
} from "./components/Icons";
import { AuditLedgerView } from "./components/AuditLedgerView";
import { ArchivalFolioView } from "./components/ArchivalFolioView";
import { DailyArchiveView } from "./components/DailyArchiveView";
import { GithubLeaderboardView } from "./components/GithubLeaderboardView";
import { ComparisonTray } from "./components/ComparisonTray";
import { SettingsAndManualModal } from "./components/SettingsAndManualModal";
import { RunAuditModal } from "./components/RunAuditModal";

export const App: React.FC = () => {
  const [theme, setTheme] = useState<ThemeId>(() => {
    const saved = localStorage.getItem("pv_theme") as ThemeId | null;
    return saved && THEME_OPTIONS.some(t => t.id === saved) ? saved : "daylight-archival";
  });
  const [layout, setLayout] = useState<ViewLayout>(() => {
    const saved = localStorage.getItem("pv_layout") as ViewLayout | null;
    return saved === "ledger" || saved === "folio" || saved === "daily" || saved === "leaderboard"
      ? saved
      : "ledger";
  });
  const [themeMenuOpen, setThemeMenuOpen] = useState(false);

  // Collection & filtering states
  const [region, setRegion] = useState<RegionScope>("all");
  const [mode, setMode] = useState<CollectionMode>("topic");
  const [commandInput, setCommandInput] = useState("");
  const [selectedTopic, setSelectedTopic] = useState("全部课题");
  const [filterQuery, setFilterQuery] = useState("");
  const [onlyActive, setOnlyActive] = useState(false);
  const [sortBy, setSortBy] = useState<"updated" | "stars" | "year">("stars");
  const [filterDates, setFilterDates] = useState<string[]>([]);

  // Data & backend states
  const [backendOnline, setBackendOnline] = useState(false);
  const [bootingEngine, setBootingEngine] = useState(true);
  const [liveRecords, setLiveRecords] = useState<IntelligenceRecord[] | null>(null);
  const [localPreviewRecords, setLocalPreviewRecords] = useState<IntelligenceRecord[]>(PREVIEW_RECORDS);
  const [topics, setTopics] = useState<string[]>(DEFAULT_TOPICS);
  const [counts, setCounts] = useState({ all: PREVIEW_RECORDS.length, cn: 3, global: 3 });

  const [selectedId, setSelectedId] = useState<string>("docshield-rag");
  const [compareIds, setCompareIds] = useState<string[]>(["docshield-rag", "crawlforge"]);

  // Live job progress banner & audit modal
  const [jobProgress, setJobProgress] = useState<CollectJobProgress | null>(null);
  const [auditModalOpen, setAuditModalOpen] = useState(false);

  // Modal & schedules & settings & GitHub auto-updater
  const [modalTab, setModalTab] = useState<SettingsModalTab | null>(null);
  const [appVersion, setAppVersion] = useState("1.0.0");
  const [schedules, setSchedules] = useState<ScheduleRule[]>(PREVIEW_SCHEDULES);
  const [settings, setSettings] = useState<SystemSettingsView>({
    githubTokenMasked: "",
    hasGithubToken: false,
    aiProviderMode: "deepseek_primary",
    deepseekBaseUrl: "https://api.deepseek.com/v1",
    deepseekModel: "deepseek-flash",
    hasDeepseekApiKey: false,
    deepseekApiKeyMasked: "",
    googleBaseUrl: "https://generativelanguage.googleapis.com",
    googleModel: "gemini-3.5-flash-lite",
    hasGoogleApiKey: false,
    googleApiKeyMasked: "",
    outboundProxy: "",
    githubLeaderboardAutoMinutes: 0,
    githubUpdateRepo: DEFAULT_GITHUB_UPDATE_REPO,
    autoUpdateCheck: false,
    autoUpdateDownload: false,
    llmBaseUrl: "https://api.deepseek.com/v1",
    llmModel: "deepseek-flash",
    hasLlmApiKey: false,
    llmApiKeyMasked: "",
    enableCnSources: true,
    enableGlobalSources: true,
    requestTimeoutSec: 20
  });
  const [updaterStatus, setUpdaterStatus] = useState<UpdaterStatus>(() => createDefaultUpdaterStatus());
  const [showPreviewWhenEmptyDb, setShowPreviewWhenEmptyDb] = useState(false);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("pv_theme", theme);
  }, [theme]);

  useEffect(() => {
    localStorage.setItem("pv_layout", layout);
  }, [layout]);

  const refreshFromBackend = useCallback(async (): Promise<boolean> => {
    const health = await checkBackendHealth();
    setBackendOnline(health.online);
    if (!health.online) {
      setLiveRecords(null);
      return false;
    }
    setAppVersion(health.version);
    setBootingEngine(false);
    try {
      const [projRes, schedRes, setRes, updRes] = await Promise.all([
        fetchProjects({
          region,
          topic: selectedTopic,
          q: filterQuery,
          onlyActive,
          sort: sortBy,
          dates: filterDates
        }),
        fetchSchedules().catch(() => PREVIEW_SCHEDULES),
        fetchSettings().catch(() => settings),
        fetchUpdaterStatus(health.version)
      ]);
      setLiveRecords(projRes.items);
      setCounts(projRes.counts);
      if (projRes.topics?.length) {
        setTopics(projRes.topics.includes("全部课题") ? projRes.topics : ["全部课题", ...projRes.topics]);
      }
      setSchedules(schedRes);
      setSettings(setRes);
      setUpdaterStatus(updRes ?? createDefaultUpdaterStatus(setRes, health.version));
    } catch {
      // keep existing view on transient error
    }
    return true;
  }, [region, selectedTopic, filterQuery, onlyActive, sortBy, filterDates]);

  useEffect(() => {
    let cancelled = false;
    let attempts = 0;
    const pollUntilOnline = async () => {
      const ok = await refreshFromBackend();
      if (cancelled || ok) return;
      attempts += 1;
      if (attempts < 20) {
        setTimeout(pollUntilOnline, 350);
      } else {
        setBootingEngine(false);
      }
    };
    pollUntilOnline();
    return () => {
      cancelled = true;
    };
  }, [refreshFromBackend]);

  const liveDbIsEmpty = backendOnline && liveRecords !== null && counts.all === 0 && filterDates.length === 0;
  const usingSampleData = !backendOnline || liveRecords === null || (liveDbIsEmpty && showPreviewWhenEmptyDb);

  const displayedRecords = useMemo(() => {
    if (!usingSampleData && liveRecords !== null) {
      if (filterDates.length === 0) return liveRecords;
      // Extra client-side safety filter if backend is pre-v1.1
      return liveRecords.filter(r => {
        const d = (r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || "").slice(0, 10);
        return !d || filterDates.includes(d);
      });
    }
    const list = localPreviewRecords.filter(r => {
      if (region !== "all" && r.region !== region) return false;
      if (selectedTopic !== "全部课题" && r.topic !== selectedTopic) return false;
      if (onlyActive && !r.github.postAwardActive) return false;
      if (filterDates.length > 0) {
        const d = (r.updatedAt || r.createdAt || r.sources[0]?.fetchedAt || "").slice(0, 10);
        if (d && !filterDates.includes(d)) return false;
      }
      if (filterQuery.trim()) {
        const q = filterQuery.trim().toLowerCase();
        const hay = [
          r.name,
          r.subtitle,
          r.summary,
          r.award.event,
          r.award.tier,
          r.github.repo,
          ...r.github.stack
        ]
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    return [...list].sort((a, b) => {
      if (sortBy === "stars") return b.github.stars - a.github.stars;
      if (sortBy === "year") return b.award.year.localeCompare(a.award.year);
      return 0;
    });
  }, [usingSampleData, liveRecords, localPreviewRecords, region, selectedTopic, onlyActive, filterQuery, sortBy, filterDates]);

  const effectiveCounts = useMemo(() => {
    if (!usingSampleData && liveRecords !== null) return counts;
    return {
      all: localPreviewRecords.length,
      cn: localPreviewRecords.filter(r => r.region === "cn").length,
      global: localPreviewRecords.filter(r => r.region === "global").length
    };
  }, [usingSampleData, liveRecords, counts, localPreviewRecords]);

  useEffect(() => {
    if (displayedRecords.length > 0 && !displayedRecords.some(r => r.id === selectedId)) {
      setSelectedId(displayedRecords[0].id);
    }
  }, [displayedRecords, selectedId]);

  const allPool = !usingSampleData && liveRecords !== null ? liveRecords : localPreviewRecords;
  const comparedRecords = useMemo(
    () => allPool.filter(r => compareIds.includes(r.id)),
    [allPool, compareIds]
  );

  const handleToggleCompare = (id: string) => {
    setCompareIds(prev => {
      if (prev.includes(id)) return prev.filter(x => x !== id);
      if (prev.length >= 3) return [...prev.slice(1), id];
      return [...prev, id];
    });
  };

  const handleSaveNotes = async (id: string, notes: string) => {
    if (backendOnline) {
      try {
        const updated = await patchProjectCuration(id, { notes });
        setLiveRecords(prev => (prev ? prev.map(r => (r.id === id ? updated : r)) : prev));
        return;
      } catch {
        // fall back locally
      }
    }
    setLocalPreviewRecords(prev =>
      prev.map(r =>
        r.id === id
          ? {
              ...r,
              curation: {
                bookmarked: r.curation?.bookmarked ?? false,
                rating: r.curation?.rating ?? 5,
                tags: r.curation?.tags ?? [],
                notes
              }
            }
          : r
      )
    );
  };

  const runCollectionWithParams = async (targetMode: CollectionMode, targetQuery: string) => {
    const queryText =
      targetQuery.trim() ||
      (targetMode === "topic"
        ? selectedTopic === "全部课题"
          ? "AI Agent / RAG"
          : selectedTopic
        : targetMode === "target"
        ? "crawl4ai"
        : "每日全网增量雷达");

    if (backendOnline) {
      try {
        setJobProgress({
          jobId: "starting",
          step: 1,
          totalSteps: 4,
          stage: "discover",
          status: "running",
          progress: 15,
          message: `已向本地引擎下发 [${targetMode}] 任务（范围：${region}，目标：${queryText}）...`,
          addedCount: 0,
          addedIds: []
        });
        await startCollectJob({ mode: targetMode, region, query: queryText, maxItems: 8 }, ev => {
          setJobProgress(ev);
        });
        await refreshFromBackend();
        return;
      } catch (err) {
        setJobProgress({
          jobId: "err",
          step: 4,
          totalSteps: 4,
          stage: "verify_persist",
          status: "failed",
          progress: 100,
          message: `采集任务异常：${err instanceof Error ? err.message : "请打开爬取记录检查详情"}`,
          addedCount: 0,
          addedIds: []
        });
        return;
      }
    }

    const steps: Array<{ step: number; stage: CollectJobProgress["stage"]; msg: string }> = [
      { step: 1, stage: "discover", msg: `[演示模拟] 正在通过免密钥通道检索「${queryText}」...` },
      { step: 2, stage: "extract", msg: "[演示模拟] 正在清洗候选网页正文与赛事获奖公示 PDF 页码锚点..." },
      { step: 3, stage: "github_telemetry", msg: "[演示模拟] 正在拉取关联 GitHub 仓库 Stars、依赖栈与最近 Commit..." },
      { step: 4, stage: "verify_persist", msg: "流水线预览完成。" }
    ];

    for (const s of steps) {
      setJobProgress({
        jobId: "preview_job",
        step: s.step,
        totalSteps: 4,
        stage: s.stage,
        status: s.step === 4 ? "done" : "running",
        progress: s.step * 25,
        message: s.msg,
        addedCount: 0,
        addedIds: []
      });
      if (s.step < 4) await new Promise(r => setTimeout(r, 420));
    }
  };

  const handleChangeLeaderboardInterval = async (minutes: AutoRefreshMinutes) => {
    setSettings(prev => ({ ...prev, githubLeaderboardAutoMinutes: minutes }));
    if (backendOnline) {
      const updated = await updateSettings({ githubLeaderboardAutoMinutes: minutes }).catch(() => null);
      if (updated) setSettings(updated);
    }
  };

  const nativeShell = isNativeMacShell();
  const currentThemeObj = THEME_OPTIONS.find(t => t.id === theme) || THEME_OPTIONS[0];

  const commandPlaceholder =
    mode === "radar"
      ? "当前为日常定时巡航模式（每次运行均自动追加写入当日 .md 归档并记录完整审计日志）"
      : mode === "topic"
      ? "输入要批量猎取的课题或技术栈（如：专利大模型、多模态 RAG、具身智能）..."
      : "输入具体项目名、团队名，或直接粘贴 GitHub / 比赛获奖页 URL 深挖...";

  return (
    <div className="h-screen flex flex-col bg-[var(--pv-bg)] text-[var(--pv-text)] overflow-hidden select-none sm:select-auto">
      {/* Top Unified macOS Native Header */}
      <header
        className={`macos-drag px-4 py-2.5 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex flex-wrap items-center justify-between gap-2.5 shrink-0 ${
          nativeShell ? "pl-20" : ""
        }`}
      >
        <div className="macos-no-drag flex items-center gap-2 shrink-0">
          <ProofVaultLogo className="w-6 h-6 shrink-0" />
          <h1 className="text-sm font-bold tracking-tight text-[var(--pv-text)] leading-tight whitespace-nowrap">
            ProofVault · 证源库
          </h1>
        </div>

        {/* Omni-Scout Unified Collection Command Bar */}
        <div className="macos-no-drag flex-1 min-w-[200px] max-w-md flex items-center gap-1.5 bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] rounded-xl px-2 py-1">
          <select
            aria-label="选择采集模式"
            value={mode}
            onChange={e => setMode(e.target.value as CollectionMode)}
            className="bg-[var(--pv-surface-subtle)] text-[var(--pv-text)] text-xs font-semibold px-2 py-1.5 rounded-lg border border-[var(--pv-border)] cursor-pointer"
          >
            <option value="radar">日常定时追踪</option>
            <option value="topic">按课题猎取</option>
            <option value="target">具体目标深挖</option>
          </select>

          <input
            type="text"
            value={commandInput}
            onChange={e => setCommandInput(e.target.value)}
            onKeyDown={e => {
              if (e.key === "Enter") runCollectionWithParams(mode, commandInput);
            }}
            placeholder={commandPlaceholder}
            className="flex-1 bg-transparent text-xs text-[var(--pv-text)] placeholder-[var(--pv-text-muted)] px-2 py-1 focus:outline-none min-w-0"
          />

          <button
            type="button"
            onClick={() => runCollectionWithParams(mode, commandInput)}
            className="px-3 py-1.5 rounded-lg bg-[var(--pv-primary)] hover:bg-[var(--pv-primary-hover)] text-[var(--pv-primary-fg)] text-xs font-semibold inline-flex items-center gap-1.5 shrink-0 transition-colors"
          >
            {mode === "radar" ? <IconRadar /> : <IconTarget />}
            <span>{mode === "radar" ? "立即巡航" : mode === "topic" ? "全网猎取" : "跨源深挖"}</span>
          </button>
        </div>

        {/* Right Controls: 4-Mode View Switcher + Audit Log + Theme + Settings */}
        <div className="macos-no-drag flex items-center gap-1.5 flex-wrap">
          <div
            className="flex items-center bg-[var(--pv-surface)] border border-[var(--pv-border)] rounded-lg p-0.5 text-xs"
            role="group"
            aria-label="切换工作视图"
          >
            <button
              type="button"
              onClick={() => setLayout("ledger")}
              className={`px-2.5 py-1 rounded-md font-semibold inline-flex items-center gap-1 transition-colors ${
                layout === "ledger"
                  ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                  : "text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
              }`}
            >
              <IconLedgerLayout />
              对账台
            </button>
            <button
              type="button"
              onClick={() => setLayout("folio")}
              className={`px-2.5 py-1 rounded-md font-semibold inline-flex items-center gap-1 transition-colors ${
                layout === "folio"
                  ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                  : "text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
              }`}
            >
              <IconFolioLayout />
              档案册
            </button>
            <button
              type="button"
              onClick={() => setLayout("daily")}
              className={`px-2.5 py-1 rounded-md font-semibold inline-flex items-center gap-1 transition-colors ${
                layout === "daily"
                  ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                  : "text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
              }`}
            >
              <IconCalendar />
              每日归档
            </button>
            <button
              type="button"
              onClick={() => setLayout("leaderboard")}
              className={`px-2.5 py-1 rounded-md font-semibold inline-flex items-center gap-1 transition-colors ${
                layout === "leaderboard"
                  ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                  : "text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
              }`}
            >
              <IconTrendUp />
              GitHub 榜
            </button>
          </div>

          <button
            type="button"
            onClick={() => setAuditModalOpen(true)}
            title="公开查看每一次爬取过程、HTTP 状态、本地原始快照与 AI 防幻觉核验记录"
            className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs font-semibold text-[var(--pv-text)] hover:bg-[var(--pv-surface-subtle)] inline-flex items-center gap-1"
          >
            <IconAuditLog />
            爬取证据
          </button>

          {/* Theme Color Switcher */}
          <div className="relative">
            <button
              type="button"
              onClick={() => setThemeMenuOpen(v => !v)}
              className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs font-semibold text-[var(--pv-text)] inline-flex items-center gap-1.5 hover:bg-[var(--pv-surface-subtle)]"
            >
              <IconPalette />
              <span>{currentThemeObj.name.split(" · ")[0]}</span>
            </button>

            {themeMenuOpen ? (
              <div className="absolute right-0 mt-1.5 w-60 rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] p-1.5 z-40 space-y-1">
                {THEME_OPTIONS.map(opt => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => {
                      setTheme(opt.id);
                      setThemeMenuOpen(false);
                    }}
                    className={`w-full px-2.5 py-2 rounded-lg text-xs flex items-center justify-between transition-colors ${
                      theme === opt.id
                        ? "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)] font-bold"
                        : "text-[var(--pv-text)] hover:bg-[var(--pv-surface-subtle)]"
                    }`}
                  >
                    <span className="flex items-center gap-2">
                      <span
                        className="w-4 h-4 rounded-full border border-black/20 inline-flex items-center justify-center"
                        style={{ backgroundColor: opt.swatchBg }}
                      >
                        <span className="w-2 h-2 rounded-full" style={{ backgroundColor: opt.swatchAccent }} />
                      </span>
                      <span>{opt.name}</span>
                    </span>
                    <span className="text-[var(--pv-text-muted)]">{opt.badge}</span>
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          <button
            type="button"
            onClick={() => setModalTab("schedules")}
            className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs font-medium text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1"
          >
            <IconClock />
            定时规则
          </button>

          <button
            type="button"
            onClick={() => setModalTab("manual")}
            className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs font-medium text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1"
          >
            <IconPlus />
            补录链接
          </button>

          {updaterStatus.updateAvailable ? (
            <button
              type="button"
              onClick={() => setModalTab("updater")}
              title="检测到 GitHub 新版本，点击一键拉取并升级"
              className="px-2.5 py-1.5 rounded-lg bg-[var(--pv-award-bg)] border border-[var(--pv-award-border)] text-xs font-bold text-[var(--pv-award-fg)] inline-flex items-center gap-1 mono tabular"
            >
              <IconRefresh />
              <span>更新 v{updaterStatus.latestVersion}</span>
            </button>
          ) : null}

          <button
            type="button"
            onClick={() => setModalTab("settings")}
            aria-label="系统设置与 GitHub 自动更新"
            title="系统设置与 GitHub 自动更新"
            className="p-1.5 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
          >
            <IconSettings />
          </button>
        </div>
      </header>

      {/* Secondary Filter & Region Scope Strip (Shown on Ledger & Folio views) */}
      {layout === "ledger" || layout === "folio" ? (
        <div className="px-4 py-2 bg-[var(--pv-surface-subtle)] border-b border-[var(--pv-border)] flex flex-wrap items-center justify-between gap-2.5 text-xs shrink-0">
          <div className="flex items-center gap-2 flex-wrap">
            <div className="flex items-center bg-[var(--pv-surface)] border border-[var(--pv-border)] rounded-lg p-0.5">
              <button
                type="button"
                onClick={() => setRegion("all")}
                className={`px-2.5 py-1 rounded-md font-semibold tabular transition-colors ${
                  region === "all"
                    ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                    : "text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
                }`}
              >
                全球联合 ({effectiveCounts.all})
              </button>
              <button
                type="button"
                onClick={() => setRegion("cn")}
                className={`px-2.5 py-1 rounded-md font-semibold tabular transition-colors ${
                  region === "cn"
                    ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                    : "text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
                }`}
              >
                仅国内 CN ({effectiveCounts.cn})
              </button>
              <button
                type="button"
                onClick={() => setRegion("global")}
                className={`px-2.5 py-1 rounded-md font-semibold tabular transition-colors ${
                  region === "global"
                    ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                    : "text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
                }`}
              >
                仅海外 Global ({effectiveCounts.global})
              </button>
            </div>

            {filterDates.length > 0 ? (
              <span className="px-2.5 py-1 rounded-full bg-[var(--pv-award-bg)] border border-[var(--pv-award-border)] text-[var(--pv-award-fg)] font-semibold inline-flex items-center gap-1.5">
                <IconCalendar className="w-3.5 h-3.5" />
                按日期筛选：{filterDates.length === 1 ? filterDates[0] : `已选 ${filterDates.length} 天`}
                <button
                  type="button"
                  onClick={() => setFilterDates([])}
                  aria-label="清除日期过滤"
                  className="hover:opacity-75"
                >
                  <IconClose className="w-3 h-3" />
                </button>
              </span>
            ) : null}

            <div className="flex items-center gap-1 flex-wrap">
              {topics.map(t => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setSelectedTopic(t)}
                  className={`px-2.5 py-1 rounded-full border transition-colors ${
                    selectedTopic === t
                      ? "bg-[var(--pv-primary-soft)] border-[var(--pv-primary)] text-[var(--pv-primary-soft-fg)] font-semibold"
                      : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)]"
                  }`}
                >
                  {t}
                </button>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            <div className="relative">
              <input
                type="text"
                value={filterQuery}
                onChange={e => setFilterQuery(e.target.value)}
                placeholder="筛选库内项目、奖项、技术栈..."
                className="w-48 pl-8 pr-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs text-[var(--pv-text)] placeholder-[var(--pv-text-muted)]"
              />
              <span className="absolute left-2.5 top-1.5 text-[var(--pv-text-muted)]">
                <IconSearch className="w-3.5 h-3.5" />
              </span>
            </div>

            <select
              aria-label="排序方式"
              value={sortBy}
              onChange={e => setSortBy(e.target.value as "updated" | "stars" | "year")}
              className="px-2 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
            >
              <option value="stars">按 Stars 排序</option>
              <option value="updated">按最近更新</option>
              <option value="year">按获奖年份</option>
            </select>

            <button
              type="button"
              onClick={() => setOnlyActive(v => !v)}
              className={`px-2.5 py-1 rounded-lg border font-medium transition-colors ${
                onlyActive
                  ? "bg-[var(--pv-verified-bg)] border-[var(--pv-verified-fg)] text-[var(--pv-verified-fg)]"
                  : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
              }`}
            >
              仅看赛后活跃
            </button>

            <button
              type="button"
              onClick={() =>
                exportRecordsFile(displayedRecords, "markdown", backendOnline, {
                  dates: filterDates,
                  groupByDate: true,
                  includeAuditTrail: true
                })
              }
              title="按日期整理导出当前列表"
              className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1"
            >
              <IconDownload />
              按日导出
            </button>

            {liveDbIsEmpty ? (
              <button
                type="button"
                onClick={() => setShowPreviewWhenEmptyDb(v => !v)}
                className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs font-semibold text-[var(--pv-link)]"
              >
                {showPreviewWhenEmptyDb ? "返回实时空库" : "预览 6 条样本"}
              </button>
            ) : null}

            <button
              type="button"
              onClick={() => refreshFromBackend()}
              title="点击刷新本地采集引擎状态"
              className={`px-2.5 py-1 rounded-lg mono text-xs border inline-flex items-center gap-1.5 ${
                backendOnline
                  ? "bg-[var(--pv-verified-bg)] border-[var(--pv-verified-fg)] text-[var(--pv-verified-fg)]"
                  : "bg-[var(--pv-award-bg)] border-[var(--pv-award-border)] text-[var(--pv-award-fg)]"
              }`}
            >
              <span
                className="w-2 h-2 rounded-full inline-block"
                style={{ backgroundColor: backendOnline ? "currentColor" : "#D97706" }}
              />
              {backendOnline
                ? liveDbIsEmpty && showPreviewWhenEmptyDb
                  ? "本地引擎就绪 · 正看演示样本"
                  : `本地引擎就绪 · 实时库 (${counts.all})`
                : bootingEngine
                ? "正在启动内置引擎..."
                : "演示样本模式"}
            </button>
          </div>
        </div>
      ) : null}

      {/* Live 4-Stage Pipeline Banner with Direct Audit Evidence Link */}
      {jobProgress ? (
        <div className="px-4 py-2 bg-[var(--pv-primary-soft)] border-b border-[var(--pv-border)] flex items-center justify-between gap-3 text-xs shrink-0">
          <div className="flex items-center gap-3 min-w-0">
            <span className="mono font-bold text-[var(--pv-primary-soft-fg)] shrink-0">
              STEP {jobProgress.step}/{jobProgress.totalSteps} ({jobProgress.progress}%)
            </span>
            <span className="text-[var(--pv-primary-soft-fg)] truncate">{jobProgress.message}</span>
          </div>
          <div className="flex items-center gap-3 shrink-0">
            <button
              type="button"
              onClick={() => setAuditModalOpen(true)}
              className="font-bold text-[var(--pv-primary-soft-fg)] underline underline-offset-4"
            >
              查看本次抓取与 AI 审计全过程
            </button>
            <button
              type="button"
              onClick={() => setJobProgress(null)}
              className="text-[var(--pv-primary-soft-fg)] font-semibold hover:underline"
            >
              收起
            </button>
          </div>
        </div>
      ) : null}

      {/* Main Content Workspace across 4 Views */}
      {layout === "ledger" ? (
        <AuditLedgerView
          records={displayedRecords}
          selectedId={selectedId}
          onSelect={setSelectedId}
          compareIds={compareIds}
          onToggleCompare={handleToggleCompare}
          onSaveNotes={handleSaveNotes}
          backendOnline={backendOnline && !usingSampleData}
          onOpenGlobalAudit={() => setAuditModalOpen(true)}
        />
      ) : layout === "folio" ? (
        <ArchivalFolioView
          records={displayedRecords}
          onSelectToLedger={id => {
            setSelectedId(id);
            setLayout("ledger");
          }}
          compareIds={compareIds}
          onToggleCompare={handleToggleCompare}
        />
      ) : layout === "daily" ? (
        <DailyArchiveView
          records={allPool}
          backendOnline={backendOnline}
          onApplyDateFilterToWorkspace={dates => {
            setFilterDates(dates);
            setLayout("ledger");
          }}
        />
      ) : (
        <GithubLeaderboardView
          records={allPool}
          backendOnline={backendOnline}
          autoRefreshMinutes={settings.githubLeaderboardAutoMinutes}
          onChangeAutoRefresh={handleChangeLeaderboardInterval}
          onDeepDiveRepo={repoUrl => {
            setMode("target");
            setCommandInput(repoUrl);
            setLayout("ledger");
            runCollectionWithParams("target", repoUrl);
          }}
        />
      )}

      {/* Resizable Shared Multi-Project Comparison Tray */}
      {layout === "ledger" || layout === "folio" ? (
        <ComparisonTray
          comparedRecords={comparedRecords}
          onRemove={handleToggleCompare}
          onClear={() => setCompareIds([])}
          onExport={fmt => exportRecordsFile(comparedRecords, fmt, backendOnline)}
        />
      ) : null}

      {/* Public Collapsible Crawl & AI Audit Evidence Modal */}
      <RunAuditModal
        open={auditModalOpen}
        onClose={() => setAuditModalOpen(false)}
        backendOnline={backendOnline}
      />

      {/* Schedules, Manual URL Entry, Dual-Engine Settings & GitHub Auto-Updater Modal */}
      <SettingsAndManualModal
        openTab={modalTab}
        onClose={() => setModalTab(null)}
        backendOnline={backendOnline}
        appVersion={appVersion}
        schedules={schedules}
        onToggleSchedule={async (id, enabled) => {
          if (backendOnline) {
            const updated = await toggleScheduleRule(id, enabled).catch(() => null);
            if (updated) {
              setSchedules(prev => prev.map(s => (s.id === id ? updated : s)));
              return;
            }
          }
          setSchedules(prev => prev.map(s => (s.id === id ? { ...s, enabled } : s)));
        }}
        onAddSchedule={async rule => {
          if (backendOnline) {
            const created = await createScheduleRule(rule).catch(() => null);
            if (created) {
              setSchedules(prev => [...prev, created]);
              return;
            }
          }
          setSchedules(prev => [
            ...prev,
            {
              id: `sched_${Date.now()}`,
              ...rule,
              enabled: true,
              lastRunAt: "尚未执行",
              nextRunAt: "按 Cron 计划触发"
            }
          ]);
        }}
        onRunScheduleNow={rule => {
          setModalTab(null);
          setMode("radar");
          setRegion(rule.region);
          setCommandInput(rule.name);
          runCollectionWithParams("radar", rule.name);
        }}
        onManualSubmit={async payload => {
          if (!backendOnline) {
            throw new Error("当前内置引擎未连接，无法执行实时网页抓取。");
          }
          await createManualProject(payload);
          setShowPreviewWhenEmptyDb(false);
          await refreshFromBackend();
        }}
        settings={settings}
        updaterStatus={updaterStatus}
        onUpdaterStatusChange={setUpdaterStatus}
        onSaveSettings={async payload => {
          if (backendOnline) {
            const updated = await updateSettings(payload);
            setSettings(updated);
            const refreshedUpdater = await fetchUpdaterStatus(appVersion);
            if (refreshedUpdater) {
              setUpdaterStatus(refreshedUpdater);
            } else {
              setUpdaterStatus(prev => ({
                ...prev,
                repo: updated.githubUpdateRepo,
                autoUpdateCheck: updated.autoUpdateCheck,
                autoUpdateDownload: updated.autoUpdateDownload
              }));
            }
          } else {
            setSettings(prev => ({
              ...prev,
              aiProviderMode: payload.aiProviderMode ?? prev.aiProviderMode,
              deepseekBaseUrl: payload.deepseekBaseUrl ?? prev.deepseekBaseUrl,
              deepseekModel: payload.deepseekModel ?? prev.deepseekModel,
              hasDeepseekApiKey: Boolean(payload.deepseekApiKey) || prev.hasDeepseekApiKey,
              deepseekApiKeyMasked: payload.deepseekApiKey ? "sk-****(待同步)" : prev.deepseekApiKeyMasked,
              googleBaseUrl: payload.googleBaseUrl ?? prev.googleBaseUrl,
              googleModel: payload.googleModel ?? prev.googleModel,
              hasGoogleApiKey: Boolean(payload.googleApiKey) || prev.hasGoogleApiKey,
              googleApiKeyMasked: payload.googleApiKey ? "AIza****(待同步)" : prev.googleApiKeyMasked,
              outboundProxy: payload.outboundProxy ?? prev.outboundProxy,
              githubLeaderboardAutoMinutes: payload.githubLeaderboardAutoMinutes ?? prev.githubLeaderboardAutoMinutes,
              githubUpdateRepo: payload.githubUpdateRepo ?? prev.githubUpdateRepo,
              autoUpdateCheck: payload.autoUpdateCheck ?? prev.autoUpdateCheck,
              autoUpdateDownload: payload.autoUpdateDownload ?? prev.autoUpdateDownload,
              hasGithubToken: Boolean(payload.githubToken) || prev.hasGithubToken,
              githubTokenMasked: payload.githubToken ? "ghp_****(待同步)" : prev.githubTokenMasked,
              enableCnSources: payload.enableCnSources ?? prev.enableCnSources,
              enableGlobalSources: payload.enableGlobalSources ?? prev.enableGlobalSources
            }));
            setUpdaterStatus(prev => ({
              ...prev,
              repo: payload.githubUpdateRepo ?? prev.repo,
              autoUpdateCheck: payload.autoUpdateCheck ?? prev.autoUpdateCheck,
              autoUpdateDownload: payload.autoUpdateDownload ?? prev.autoUpdateDownload
            }));
          }
        }}
      />
    </div>
  );
};
