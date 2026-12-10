import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AutoRefreshMinutes,
  CollectJobProgress,
  ContentSection,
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
  createDefaultSettings,
  createDefaultUpdaterStatus,
  createManualProject,
  createScheduleRule,
  exportRecordsFile,
  fetchProjects,
  fetchSchedules,
  fetchSettings,
  fetchUpdaterStatus,
  isNativeMacShell,
  patchProjectCuration,
  startCollectJob,
  syncObsidianVault,
  toggleScheduleRule,
  updateSettings
} from "./services/apiClient";
import {
  IconAward,
  IconBook,
  IconCalendar,
  IconChevronDown,
  IconCpu,
  IconFolder,
  IconGithub,
  IconGlobe,
  IconPalette,
  IconRefresh,
  IconSearch,
  IconSettings,
  ProofVaultLogo
} from "./components/Icons";
import { DailyContentView } from "./components/DailyContentView";
import { AuditLedgerView } from "./components/AuditLedgerView";
import { ArchivalFolioView } from "./components/ArchivalFolioView";
import { GithubLeaderboardView } from "./components/GithubLeaderboardView";
import { ComparisonTray } from "./components/ComparisonTray";
import { SettingsAndManualModal } from "./components/SettingsAndManualModal";
import { UpdateConfirmModal } from "./components/UpdateConfirmModal";

export const App: React.FC = () => {
  const [theme, setTheme] = useState<ThemeId>(() => {
    const saved = localStorage.getItem("pv_theme") as ThemeId | null;
    return saved && THEME_OPTIONS.some(t => t.id === saved) ? saved : "daylight-archival";
  });

  // v2.0 Default First Page = Clean Editorial "每日内容" (daily)
  const [layout, setLayout] = useState<ViewLayout>(() => {
    const saved = localStorage.getItem("pv_layout_v2") as ViewLayout | null;
    return saved === "daily" ||
      saved === "papers" ||
      saved === "awards" ||
      saved === "github" ||
      saved === "leaderboard" ||
      saved === "ledger" ||
      saved === "folio"
      ? saved
      : "daily";
  });

  const [themeMenuOpen, setThemeMenuOpen] = useState(false);
  const [moreMenuOpen, setMoreMenuOpen] = useState(false);

  // Secondary filtering states (only shown when user enters advanced ledger/folio views)
  const [region, setRegion] = useState<RegionScope>("all");
  const [selectedTopic, setSelectedTopic] = useState("全部课题");
  const [filterQuery, setFilterQuery] = useState("");
  const [onlyActive, setOnlyActive] = useState(false);
  const [sortBy, setSortBy] = useState<"updated" | "stars" | "year">("stars");

  // Data & backend states
  const [backendOnline, setBackendOnline] = useState(false);
  const [bootingEngine, setBootingEngine] = useState(true);
  const [liveRecords, setLiveRecords] = useState<IntelligenceRecord[] | null>(null);
  const [localPreviewRecords, setLocalPreviewRecords] = useState<IntelligenceRecord[]>(PREVIEW_RECORDS);
  const [topics, setTopics] = useState<string[]>(DEFAULT_TOPICS);
  const [counts, setCounts] = useState({ all: PREVIEW_RECORDS.length, cn: 3, global: 4 });
  const [refreshTrigger, setRefreshTrigger] = useState(0);

  const [selectedId, setSelectedId] = useState<string>("paper-longcite-v2");
  const [compareIds, setCompareIds] = useState<string[]>([]);

  // Live update progress & section confirmation modal
  const [jobProgress, setJobProgress] = useState<CollectJobProgress | null>(null);
  const [pendingConfirmSection, setPendingConfirmSection] = useState<ContentSection | null>(null);
  const [obsidianSyncMsg, setObsidianSyncMsg] = useState<string>("");

  // Settings & GitHub Auto-Updater
  const [modalTab, setModalTab] = useState<SettingsModalTab | null>(null);
  const [appVersion, setAppVersion] = useState("1.0.0");
  const [schedules, setSchedules] = useState<ScheduleRule[]>(PREVIEW_SCHEDULES);
  const [settings, setSettings] = useState<SystemSettingsView>(() => createDefaultSettings());
  const [updaterStatus, setUpdaterStatus] = useState<UpdaterStatus>(() => createDefaultUpdaterStatus());
  const [showPreviewWhenEmptyDb, setShowPreviewWhenEmptyDb] = useState(false);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("pv_theme", theme);
  }, [theme]);

  useEffect(() => {
    localStorage.setItem("pv_layout_v2", layout);
  }, [layout]);

  const refreshFromBackend = useCallback(async (): Promise<boolean> => {
    const health = await checkBackendHealth();
    setBackendOnline(health.online);
    if (!health.online) {
      setLiveRecords(null);
      return false;
    }
    if (typeof window !== "undefined") {
      window.__PROOFVAULT_APP_READY__ = true;
    }
    setAppVersion(health.version);
    setBootingEngine(false);
    try {
      const [projRes, schedRes, setRes, updRes] = await Promise.all([
        fetchProjects({
          region: "all",
          topic: "全部课题",
          q: "",
          onlyActive: false,
          sort: sortBy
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
      setRefreshTrigger(n => n + 1);
    } catch {
      // keep existing view on transient error
    }
    return true;
  }, [sortBy]);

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
        if (typeof window !== "undefined") {
          window.__PROOFVAULT_APP_READY__ = true;
        }
      }
    };
    pollUntilOnline();
    return () => {
      cancelled = true;
    };
  }, [refreshFromBackend]);

  const liveDbIsEmpty = backendOnline && liveRecords !== null && counts.all === 0;
  const usingSampleData = !backendOnline || liveRecords === null || (liveDbIsEmpty && showPreviewWhenEmptyDb);
  const allPool = !usingSampleData && liveRecords !== null ? liveRecords : localPreviewRecords;

  const displayedRecords = useMemo(() => {
    const list = allPool.filter(r => {
      if (region !== "all" && r.region !== region) return false;
      if (selectedTopic !== "全部课题" && r.topic !== selectedTopic) return false;
      if (onlyActive && !r.github.postAwardActive) return false;
      if (filterQuery.trim()) {
        const q = filterQuery.trim().toLowerCase();
        const hay = [
          r.name,
          r.subtitle,
          r.summary,
          r.award.event,
          r.award.tier,
          r.github.repo,
          r.paper?.arxivId ?? "",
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
  }, [allPool, region, selectedTopic, onlyActive, filterQuery, sortBy]);

  useEffect(() => {
    if (displayedRecords.length > 0 && !displayedRecords.some(r => r.id === selectedId)) {
      setSelectedId(displayedRecords[0].id);
    }
  }, [displayedRecords, selectedId]);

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
        // fallback locally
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

  const executeSectionUpdate = async (targetSection: ContentSection, customTopic = "") => {
    const sectionName =
      targetSection === "papers"
        ? "前沿论文与版本迭代"
        : targetSection === "awards"
        ? "比赛获奖精选"
        : targetSection === "github"
        ? "GitHub 开源项目"
        : "每日全部启用板块";

    const queryText =
      customTopic.trim() ||
      (targetSection === "papers"
        ? "arXiv 最新论文与版本修订迭代"
        : targetSection === "awards"
        ? "国内外赛事获奖作品"
        : targetSection === "github"
        ? "GitHub 高潜开源仓库"
        : "每日精选内容更新");

    if (backendOnline) {
      try {
        setJobProgress({
          jobId: "starting",
          step: 1,
          totalSteps: 4,
          stage: "discover",
          status: "running",
          progress: 15,
          message: `正在更新「${sectionName}」并按设定范围与语言生成 .md 文档…`,
          addedCount: 0,
          addedIds: []
        });
        await startCollectJob(
          {
            mode: customTopic.trim() ? "topic" : "radar",
            region: settings.defaultRegionScope,
            query: queryText,
            maxItems: 8,
            section: targetSection,
            sections: targetSection === "all" ? settings.enabledSections : [targetSection],
            language: settings.outputLanguage
          },
          ev => setJobProgress(ev)
        );
        await refreshFromBackend();
        if (settings.obsidianEnabled && settings.obsidianVaultPath) {
          await handleSyncObsidian();
        }
        return;
      } catch (err) {
        setJobProgress({
          jobId: "err",
          step: 4,
          totalSteps: 4,
          stage: "verify_persist",
          status: "failed",
          progress: 100,
          message: `更新未完成：${err instanceof Error ? err.message : "请检查网络或代理设置"}`,
          addedCount: 0,
          addedIds: []
        });
        return;
      }
    }

    setJobProgress({
      jobId: "preview",
      step: 4,
      totalSteps: 4,
      stage: "verify_persist",
      status: "done",
      progress: 100,
      message: `已刷新「${sectionName}」本地预览卡片。`,
      addedCount: 0,
      addedIds: []
    });
  };

  // Fixed section update button handler: respects settings.confirmBeforeUpdate!
  const handleRequestSectionUpdate = (targetSection: ContentSection) => {
    if (settings.confirmBeforeUpdate) {
      setPendingConfirmSection(targetSection);
    } else {
      executeSectionUpdate(targetSection);
    }
  };

  const handleSyncObsidian = async (dates?: string[]) => {
    if (!settings.obsidianVaultPath) {
      setModalTab("obsidian");
      return;
    }
    try {
      const res = await syncObsidianVault({
        vaultPath: settings.obsidianVaultPath,
        subfolder: settings.obsidianSubfolder,
        dates
      });
      setObsidianSyncMsg(`已同步 ${res.syncedFilesCount} 份文档至 Obsidian`);
    } catch (err) {
      setObsidianSyncMsg(err instanceof Error ? err.message : "Obsidian 同步失败");
    }
  };

  const handleSaveSettings = async (payload: Parameters<typeof updateSettings>[0]) => {
    if (backendOnline) {
      const updated = await updateSettings(payload);
      setSettings(updated);
      const refreshedUpdater = await fetchUpdaterStatus(appVersion);
      if (refreshedUpdater) {
        setUpdaterStatus(refreshedUpdater);
      }
    } else {
      setSettings(prev => ({ ...prev, ...payload } as SystemSettingsView));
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

  const activeSectionForFixedButton: ContentSection =
    layout === "papers"
      ? "papers"
      : layout === "awards"
      ? "awards"
      : layout === "github"
      ? "github"
      : "all";

  const fixedUpdateText =
    layout === "papers"
      ? "更新论文板块"
      : layout === "awards"
      ? "更新获奖板块"
      : layout === "github"
      ? "更新开源板块"
      : "更新每日内容";

  const activeEngineShortLabel =
    settings.aiProviderMode === "rules_only"
      ? "纯规则 · ¥0"
      : settings.aiProviderMode === "local_only" || settings.aiProviderMode === "local_primary"
      ? `本地 ${settings.localLlmModel}`
      : settings.aiProviderMode === "google_only" || settings.aiProviderMode === "google_primary"
      ? settings.googleModel
      : settings.deepseekModel;

  return (
    <div className="h-screen flex flex-col bg-[var(--pv-bg)] text-[var(--pv-text)] overflow-hidden select-none sm:select-auto">
      {/* ====================================================================
          ROW 1: Ultra-Clean Minimalist Top Bar (Brand + Essential Window Actions)
         ==================================================================== */}
      <header
        className={`macos-drag px-5 py-2.5 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex items-center justify-between gap-3 shrink-0 ${
          nativeShell ? "pl-20" : ""
        }`}
      >
        <div className="macos-no-drag flex items-center gap-2.5">
          <ProofVaultLogo className="w-6 h-6 shrink-0" />
          <h1 className="text-sm font-bold tracking-tight text-[var(--pv-text)]">
            ProofVault · 证源库
          </h1>
          <span className="hidden sm:inline-block text-xs text-[var(--pv-text-muted)]">
            每日科技、开源与论文精选日报
          </span>
        </div>

        <div className="macos-no-drag flex items-center gap-2">
          {/* Discreet Engine Status Pill (also satisfies native shell readiness probe) */}
          <button
            type="button"
            onClick={() => refreshFromBackend()}
            title="点击刷新本地采集引擎状态"
            className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs text-[var(--pv-text-muted)] hover:text-[var(--pv-text)] inline-flex items-center gap-1.5 mono tabular"
          >
            <span
              className="w-1.5 h-1.5 rounded-full inline-block"
              style={{ backgroundColor: backendOnline ? "var(--pv-verified-fg)" : "#D97706" }}
            />
            <span>
              {backendOnline
                ? `本地引擎就绪 · 实时库 (${counts.all})`
                : bootingEngine
                ? "正在启动引擎…"
                : "离线预览"}
            </span>
          </button>

          {liveDbIsEmpty ? (
            <button
              type="button"
              onClick={() => setShowPreviewWhenEmptyDb(v => !v)}
              className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs text-[var(--pv-link)] font-medium"
            >
              {showPreviewWhenEmptyDb ? "返回实时空库" : "预览 6 条样本"}
            </button>
          ) : null}

          {updaterStatus.updateAvailable ? (
            <button
              type="button"
              onClick={() => setModalTab("updater")}
              className="px-2.5 py-1 rounded-lg bg-[var(--pv-award-bg)] border border-[var(--pv-award-border)] text-xs font-bold text-[var(--pv-award-fg)] inline-flex items-center gap-1 mono tabular"
            >
              <IconRefresh />
              <span>更新 v{updaterStatus.latestVersion}</span>
            </button>
          ) : null}

          {/* Theme Switcher */}
          <div className="relative">
            <button
              type="button"
              onClick={() => setThemeMenuOpen(v => !v)}
              className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs font-medium text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1.5"
            >
              <IconPalette className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">{currentThemeObj.name.split(" · ")[0]}</span>
            </button>
            {themeMenuOpen ? (
              <div className="absolute right-0 mt-1.5 w-56 rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] p-1.5 z-40 space-y-1">
                {THEME_OPTIONS.map(opt => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => {
                      setTheme(opt.id);
                      setThemeMenuOpen(false);
                    }}
                    className={`w-full px-2.5 py-2 rounded-lg text-xs flex items-center justify-between ${
                      theme === opt.id
                        ? "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)] font-bold"
                        : "text-[var(--pv-text)] hover:bg-[var(--pv-surface-subtle)]"
                    }`}
                  >
                    <span className="flex items-center gap-2">
                      <span
                        className="w-3.5 h-3.5 rounded-full border border-black/20 inline-flex items-center justify-center"
                        style={{ backgroundColor: opt.swatchBg }}
                      >
                        <span className="w-1.5 h-1.5 rounded-full" style={{ backgroundColor: opt.swatchAccent }} />
                      </span>
                      <span>{opt.name}</span>
                    </span>
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          <button
            type="button"
            onClick={() => setModalTab("content")}
            className="px-3 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs font-semibold text-[var(--pv-text)] hover:bg-[var(--pv-surface-subtle)] inline-flex items-center gap-1.5"
          >
            <IconSettings className="w-3.5 h-3.5" />
            <span>设置</span>
          </button>
        </div>
      </header>

      {/* ====================================================================
          ROW 2: Clean Secondary Classification & Per-Section Fixed Update Bar
         ==================================================================== */}
      <nav
        aria-label="内容板块与精准分类栏"
        className="px-5 py-2 bg-[var(--pv-surface-subtle)] border-b border-[var(--pv-border)] flex flex-wrap items-center justify-between gap-2.5 text-xs shrink-0"
      >
        {/* Left: Core Daily Content + 3 Focused Sections + Secondary More Tools Dropdown */}
        <div className="flex items-center gap-1.5 flex-wrap">
          <button
            type="button"
            onClick={() => setLayout("daily")}
            className={`px-3 py-1.5 rounded-lg font-semibold inline-flex items-center gap-1.5 transition-colors ${
              layout === "daily"
                ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface)] hover:text-[var(--pv-text)]"
            }`}
          >
            <IconCalendar className="w-3.5 h-3.5" />
            <span>每日内容</span>
          </button>

          <button
            type="button"
            onClick={() => setLayout("papers")}
            className={`px-3 py-1.5 rounded-lg font-semibold inline-flex items-center gap-1.5 transition-colors ${
              layout === "papers"
                ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface)] hover:text-[var(--pv-text)]"
            }`}
          >
            <IconBook className="w-3.5 h-3.5" />
            <span>论文迭代</span>
          </button>

          <button
            type="button"
            onClick={() => setLayout("awards")}
            className={`px-3 py-1.5 rounded-lg font-semibold inline-flex items-center gap-1.5 transition-colors ${
              layout === "awards"
                ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface)] hover:text-[var(--pv-text)]"
            }`}
          >
            <IconAward className="w-3.5 h-3.5" />
            <span>比赛获奖</span>
          </button>

          <button
            type="button"
            onClick={() => setLayout("github")}
            className={`px-3 py-1.5 rounded-lg font-semibold inline-flex items-center gap-1.5 transition-colors ${
              layout === "github"
                ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface)] hover:text-[var(--pv-text)]"
            }`}
          >
            <IconGithub className="w-3.5 h-3.5" />
            <span>GitHub 开源</span>
          </button>

          {/* Advanced Views Tucked Cleanly into Secondary Menu */}
          <div className="relative">
            <button
              type="button"
              onClick={() => setMoreMenuOpen(v => !v)}
              className={`px-3 py-1.5 rounded-lg font-medium inline-flex items-center gap-1 transition-colors ${
                layout === "leaderboard" || layout === "ledger" || layout === "folio"
                  ? "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)] font-semibold"
                  : "text-[var(--pv-text-muted)] hover:bg-[var(--pv-surface)] hover:text-[var(--pv-text)]"
              }`}
            >
              <span>
                {layout === "leaderboard"
                  ? "更多：GitHub 实时榜"
                  : layout === "ledger"
                  ? "更多：深度对账台"
                  : layout === "folio"
                  ? "更多：双列档案册"
                  : "更多分类与工具"}
              </span>
              <IconChevronDown className="w-3.5 h-3.5" />
            </button>

            {moreMenuOpen ? (
              <div className="absolute left-0 mt-1.5 w-52 rounded-xl bg-[var(--pv-surface)] border border-[var(--pv-border-strong)] p-1.5 z-40 space-y-1">
                <button
                  type="button"
                  onClick={() => {
                    setLayout("leaderboard");
                    setMoreMenuOpen(false);
                  }}
                  className="w-full px-3 py-2 rounded-lg text-left hover:bg-[var(--pv-surface-subtle)] text-[var(--pv-text)] font-medium"
                >
                  GitHub 实时星标排行榜
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setLayout("ledger");
                    setMoreMenuOpen(false);
                  }}
                  className="w-full px-3 py-2 rounded-lg text-left hover:bg-[var(--pv-surface-subtle)] text-[var(--pv-text)] font-medium"
                >
                  历史全库检索与对账台
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setLayout("folio");
                    setMoreMenuOpen(false);
                  }}
                  className="w-full px-3 py-2 rounded-lg text-left hover:bg-[var(--pv-surface-subtle)] text-[var(--pv-text)] font-medium"
                >
                  双列卡片档案册
                </button>
                <div className="border-t border-[var(--pv-border)] my-1" />
                <button
                  type="button"
                  onClick={() => {
                    setMoreMenuOpen(false);
                    setModalTab("schedules");
                  }}
                  className="w-full px-3 py-2 rounded-lg text-left hover:bg-[var(--pv-surface-subtle)] text-[var(--pv-text-secondary)]"
                >
                  手工补录链接与定时规则…
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setMoreMenuOpen(false);
                    setModalTab("obsidian");
                  }}
                  className="w-full px-3 py-2 rounded-lg text-left hover:bg-[var(--pv-surface-subtle)] text-[var(--pv-text-secondary)]"
                >
                  连接 Obsidian 知识库…
                </button>
              </div>
            ) : null}
          </div>
        </div>

        {/* Right: Quick Preference Indicators + Fixed Section Update Button */}
        <div className="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            onClick={() => setModalTab("content")}
            title="点击修改生成范围与文字语言"
            className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1.5"
          >
            <IconGlobe className="w-3.5 h-3.5" />
            <span>
              {settings.defaultRegionScope === "cn"
                ? "仅国内"
                : settings.defaultRegionScope === "global"
                ? "仅海外"
                : "全球"}
              {" · "}
              {settings.outputLanguage === "zh"
                ? "中文"
                : settings.outputLanguage === "en"
                ? "English"
                : "原语言"}
            </span>
          </button>

          <button
            type="button"
            onClick={() => setModalTab("models")}
            title="点击切换 DeepSeek / Gemini 版本或本地部署模型"
            className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1.5 mono"
          >
            <IconCpu className="w-3.5 h-3.5" />
            <span>{activeEngineShortLabel}</span>
          </button>

          {settings.obsidianEnabled && settings.obsidianVaultPath ? (
            <button
              type="button"
              onClick={() => handleSyncObsidian()}
              title={`已连接 Obsidian: ${settings.obsidianVaultPath}`}
              className="px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)] hover:text-[var(--pv-text)] inline-flex items-center gap-1"
            >
              <IconFolder className="w-3.5 h-3.5" />
              <span>Obsidian</span>
            </button>
          ) : null}

          <button
            type="button"
            onClick={() => handleRequestSectionUpdate(activeSectionForFixedButton)}
            className="px-3 py-1.5 rounded-lg bg-[var(--pv-primary)] hover:bg-[var(--pv-primary-hover)] text-[var(--pv-primary-fg)] font-semibold inline-flex items-center gap-1.5 transition-colors"
          >
            <IconRefresh />
            <span>{fixedUpdateText}</span>
          </button>
        </div>
      </nav>

      {/* Secondary Search Strip ONLY when inside Advanced Ledger/Folio Views */}
      {layout === "ledger" || layout === "folio" ? (
        <div className="px-5 py-2 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex flex-wrap items-center justify-between gap-2 text-xs shrink-0">
          <div className="flex items-center gap-1.5 flex-wrap">
            {(["all", "cn", "global"] as const).map(r => (
              <button
                key={r}
                type="button"
                onClick={() => setRegion(r)}
                className={`px-2.5 py-1 rounded-md font-semibold ${
                  region === r
                    ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                    : "bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
                }`}
              >
                {r === "all" ? "全部范围" : r === "cn" ? "仅国内" : "仅海外"}
              </button>
            ))}
            {topics.map(t => (
              <button
                key={t}
                type="button"
                onClick={() => setSelectedTopic(t)}
                className={`px-2.5 py-1 rounded-full border ${
                  selectedTopic === t
                    ? "bg-[var(--pv-primary-soft)] border-[var(--pv-primary)] text-[var(--pv-primary-soft-fg)] font-semibold"
                    : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
                }`}
              >
                {t}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-2">
            <div className="relative">
              <input
                type="text"
                value={filterQuery}
                onChange={e => setFilterQuery(e.target.value)}
                placeholder="检索全库历史项目、论文、技术栈…"
                className="w-52 pl-8 pr-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs text-[var(--pv-text)]"
              />
              <span className="absolute left-2.5 top-1.5 text-[var(--pv-text-muted)]">
                <IconSearch className="w-3.5 h-3.5" />
              </span>
            </div>
            <select
              value={sortBy}
              onChange={e => setSortBy(e.target.value as "updated" | "stars" | "year")}
              className="px-2 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
            >
              <option value="stars">按 Stars</option>
              <option value="updated">按更新时间</option>
              <option value="year">按年份</option>
            </select>
            <button
              type="button"
              onClick={() => setOnlyActive(v => !v)}
              className={`px-2.5 py-1 rounded-lg border ${
                onlyActive
                  ? "bg-[var(--pv-verified-bg)] border-[var(--pv-verified-fg)] text-[var(--pv-verified-fg)]"
                  : "bg-[var(--pv-surface)] border-[var(--pv-border)] text-[var(--pv-text-secondary)]"
              }`}
            >
              仅看持续活跃
            </button>
          </div>
        </div>
      ) : null}

      {/* Quiet Progress Strip During Active Update */}
      {jobProgress ? (
        <div className="px-5 py-2 bg-[var(--pv-primary-soft)] border-b border-[var(--pv-border)] flex items-center justify-between gap-3 text-xs shrink-0">
          <div className="flex items-center gap-3 min-w-0">
            <span className="mono tabular font-bold text-[var(--pv-primary-soft-fg)] shrink-0">
              {jobProgress.progress}%
            </span>
            <span className="text-[var(--pv-primary-soft-fg)] truncate">{jobProgress.message}</span>
          </div>
          <button
            type="button"
            onClick={() => setJobProgress(null)}
            className="text-[var(--pv-primary-soft-fg)] font-semibold hover:underline shrink-0"
          >
            收起
          </button>
        </div>
      ) : null}

      {/* Main Content Area: Calm Editorial Daily Content by Default */}
      {layout === "daily" || layout === "papers" || layout === "awards" || layout === "github" ? (
        <DailyContentView
          sectionFilter={
            layout === "papers"
              ? "papers"
              : layout === "awards"
              ? "awards"
              : layout === "github"
              ? "github"
              : "all"
          }
          records={allPool}
          backendOnline={backendOnline}
          settings={settings}
          onRequestSectionUpdate={handleRequestSectionUpdate}
          onSyncObsidian={handleSyncObsidian}
          obsidianSyncMsg={obsidianSyncMsg}
          refreshTrigger={refreshTrigger}
        />
      ) : layout === "ledger" ? (
        <AuditLedgerView
          records={displayedRecords}
          selectedId={selectedId}
          onSelect={setSelectedId}
          compareIds={compareIds}
          onToggleCompare={handleToggleCompare}
          onSaveNotes={handleSaveNotes}
          backendOnline={backendOnline && !usingSampleData}
          onOpenGlobalAudit={() => setLayout("daily")}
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
      ) : (
        <GithubLeaderboardView
          records={allPool}
          backendOnline={backendOnline}
          autoRefreshMinutes={settings.githubLeaderboardAutoMinutes}
          onChangeAutoRefresh={handleChangeLeaderboardInterval}
          onDeepDiveRepo={repoUrl => {
            createManualProject({ url: repoUrl, region: "global", topic: "GitHub 开源" })
              .then(() => refreshFromBackend())
              .catch(() => null);
            setLayout("github");
          }}
        />
      )}

      {layout === "ledger" || layout === "folio" ? (
        <ComparisonTray
          comparedRecords={comparedRecords}
          onRemove={handleToggleCompare}
          onClear={() => setCompareIds([])}
          onExport={fmt =>
            exportRecordsFile(comparedRecords, fmt, backendOnline, {
              language: settings.outputLanguage,
              auditDefaultExpanded: settings.auditDefaultExpanded
            })
          }
        />
      ) : null}

      {/* Optional Update Confirmation Dialog (can be turned off in Settings!) */}
      <UpdateConfirmModal
        openSection={pendingConfirmSection}
        settings={settings}
        onCancel={() => setPendingConfirmSection(null)}
        onConfirm={async ({ section, customTopicQuery, disableFutureConfirm }) => {
          setPendingConfirmSection(null);
          if (disableFutureConfirm) {
            await handleSaveSettings({ confirmBeforeUpdate: false }).catch(() => null);
          }
          await executeSectionUpdate(section, customTopicQuery);
        }}
      />

      {/* Unified Settings Modal */}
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
          setLayout("daily");
          executeSectionUpdate("all", rule.name);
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
        onSaveSettings={handleSaveSettings}
      />
    </div>
  );
};
