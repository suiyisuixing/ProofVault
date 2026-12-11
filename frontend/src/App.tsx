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
import { THEME_OPTIONS } from "./theme/themes";
import {
  saveViewPreference,
  checkBackendHealth,
  CollectProgressUnavailableError,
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
  runScheduleNow,
  toggleScheduleRule,
  updateSettings
} from "./services/apiClient";
import {
  IconAuditLog,
  IconCalendar,
  IconFolder,
  IconGithub,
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
import { RunAuditView } from "./components/RunAuditView";
import { LiveSearchView } from "./components/LiveSearchView";
import { UpdateConfirmModal } from "./components/UpdateConfirmModal";
import { ResearchView } from "./components/ResearchView";
import { WorkspaceView } from "./components/WorkspaceView";
import { DisciplineToggle } from "./components/ProjectEvidenceDates";
import { initialSettingsTab } from "./workspaceReading";

const PRIMARY_NAV = [
  { id: "diligence", label: "项目与名单穿透尽调", icon: IconSearch },
  { id: "daily", label: "线索发现流", icon: IconCalendar },
  { id: "folio", label: "档案与盯盘", icon: IconFolder },
  { id: "audit", label: "运行审计记录", icon: IconAuditLog }
] as const;

const DISCOVERY_NAV = [
  { id: "daily", label: "每日内容" },
  { id: "ledger", label: "全网与库内搜索" },
  { id: "leaderboard", label: "GitHub 实时排行榜", icon: IconGithub }
] as const;

const FOLIO_NAV = {
  archive: "档案卡片", research: "投研研究", watchlist: "盯盘与异动台"
} as const;

type FolioView = keyof typeof FOLIO_NAV;

export const App: React.FC = () => {
  const [theme, setTheme] = useState<ThemeId>(() => {
    const saved = localStorage.getItem("pv_theme") as ThemeId | null;
    return saved && THEME_OPTIONS.some(t => t.id === saved) ? saved : "daylight-archival";
  });

  const [layout, setLayout] = useState<ViewLayout>(() => {
    const saved = localStorage.getItem("pv_layout_v3");
    return [...PRIMARY_NAV, ...DISCOVERY_NAV].find(item => item.id === saved)?.id ?? "diligence";
  });
  const [dailySection, setDailySection] = useState<ContentSection>(() => {
    const saved = localStorage.getItem("pv_layout_v2");
    return saved === "papers" || saved === "awards" || saved === "github" ? saved : "all";
  });
  const [dailyViewRegion, setDailyViewRegion] = useState<RegionScope>("all");
  const [folioView, setFolioView] = useState<FolioView>("archive");
  const [diligenceTarget, setDiligenceTarget] = useState<{ id?: string; query?: string } | null>(null);
  const [earlyResearch, setEarlyResearch] = useState(false);
  const [showAllDisciplines, setShowAllDisciplines] = useState(false);
  const [researchProject, setResearchProject] = useState<{ id: string; name: string } | null>(null);
  const [searchSeed, setSearchSeed] = useState("");
  const [ledgerDetailOpen, setLedgerDetailOpen] = useState(false);
  const [themeMenuOpen, setThemeMenuOpen] = useState(false);
  const [notice, setNotice] = useState("");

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
  const [topics, setTopics] = useState<string[]>(["全部课题"]);
  const [counts, setCounts] = useState({ all: 0, cn: 0, global: 0 });
  const [refreshTrigger, setRefreshTrigger] = useState(0);

  const [selectedId, setSelectedId] = useState("");
  const [compareIds, setCompareIds] = useState<string[]>([]);

  // Live update progress & section confirmation modal
  const [jobProgress, setJobProgress] = useState<CollectJobProgress | null>(null);
  const [collecting, setCollecting] = useState(false);
  const [pendingConfirmSection, setPendingConfirmSection] = useState<ContentSection | null>(null);

  // Settings & GitHub Auto-Updater
  const [modalTab, setModalTab] = useState<SettingsModalTab | null>(() =>
    initialSettingsTab(typeof window === "undefined" ? "" : window.location.search));
  const [healthIsTrial, setHealthIsTrial] = useState(false);
  const [appVersion, setAppVersion] = useState("1.2.0");
  const [schedules, setSchedules] = useState<ScheduleRule[]>([]);
  const [settings, setSettings] = useState<SystemSettingsView>(() => createDefaultSettings());
  const [updaterStatus, setUpdaterStatus] = useState<UpdaterStatus>(() => createDefaultUpdaterStatus());

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    saveViewPreference("pv_theme", theme);
  }, [theme]);

  useEffect(() => {
    saveViewPreference("pv_layout_v3", layout);
  }, [layout]);

  const refreshFromBackend = useCallback(async (): Promise<boolean> => {
    const health = await checkBackendHealth();
    setNotice("");
    setBackendOnline(health.online);
    if (!health.online) {
      setLiveRecords(null);
      setSchedules([]);
      return false;
    }
    if (typeof window !== "undefined") {
      window.__PROOFVAULT_APP_READY__ = true;
    }
    setAppVersion(health.version);
    setHealthIsTrial(health.releaseChannel === "trial");
    setBootingEngine(false);
    const [projects, rules, prefs, updater] = await Promise.allSettled([
      fetchProjects({ region: "all", topic: "全部课题", q: "", onlyActive: false, sort: "updated" }),
      fetchSchedules(), fetchSettings(), fetchUpdaterStatus(health.version)
    ]);
    if (projects.status === "fulfilled") {
      const { items, counts, topics } = projects.value;
      setLiveRecords(items);
      setCounts(counts);
      setTopics(["全部课题", ...topics.filter(topic => topic !== "全部课题")]);
      setRefreshTrigger(n => n + 1);
    }
    if (rules.status === "fulfilled") setSchedules(rules.value);
    if (prefs.status === "fulfilled") setSettings(prefs.value);
    if (updater.status === "fulfilled" && updater.value) setUpdaterStatus(updater.value);
    if ([projects, rules, prefs].some(result => result.status === "rejected")) {
      setNotice("部分数据读取失败。点击右上角本地引擎状态可以重试。");
    }
    return true;
  }, []);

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

  const allPool = liveRecords ?? [];

  const displayedRecords = useMemo(() => {
    const list = allPool.filter(r => {
      if (region !== "all" && r.region !== region) return false;
      if (selectedTopic !== "全部课题" && r.topic !== selectedTopic) return false;
      if (!showAllDisciplines && r.softwareTrack === "other") return false;
      if (onlyActive && r.vitality !== "confirmed_post_award_active") return false;
      if (filterQuery.trim()) {
        const q = filterQuery.trim().toLowerCase();
        const hay = [
          r.name,
          r.subtitle,
          r.topic,
          r.github.url,
          ...r.sources.map(source => source.url),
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
      return (b.updatedAt || b.createdAt || "").localeCompare(a.updatedAt || a.createdAt || "");
    });
  }, [allPool, region, selectedTopic, onlyActive, filterQuery, sortBy, showAllDisciplines]);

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
    const updated = await patchProjectCuration(id, { notes });
    setLiveRecords(prev => prev?.map(r => (r.id === id ? updated : r)) ?? null);
  };

  const executeSectionUpdate = async (
    targetSection: ContentSection,
    customTopic = "",
    generationRegion: RegionScope = settings.defaultRegionScope
  ) => {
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
      if (collecting) return;
      setCollecting(true);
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
            region: generationRegion,
            query: queryText,
            maxItems: settings.defaultUpdateMaxItems,
            section: targetSection,
            sections: targetSection === "all" ? settings.enabledSections : [targetSection],
            language: settings.outputLanguage
          },
          ev => setJobProgress(ev)
        );
        await refreshFromBackend();
        return;
      } catch (err) {
        if (err instanceof CollectProgressUnavailableError) {
          setJobProgress(null);
          setNotice(err.message);
          return;
        }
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
      } finally {
        setCollecting(false);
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

  const handleSaveSettings = async (payload: Parameters<typeof updateSettings>[0]) => {
    if (backendOnline) {
      const updated = await updateSettings(payload);
      setSettings(updated);
      const refreshedUpdater = await fetchUpdaterStatus(appVersion);
      if (refreshedUpdater) {
        setUpdaterStatus(refreshedUpdater);
      }
    } else {
      throw new Error("本地引擎未连接，设置尚未保存。");
    }
  };

  const handleChangeLeaderboardInterval = async (minutes: AutoRefreshMinutes) => {
    try {
      await handleSaveSettings({ githubLeaderboardAutoMinutes: minutes });
    } catch {
      setNotice("刷新频率未保存，请检查本地引擎后重试。");
    }
  };

  const nativeShell = isNativeMacShell();
  const isTrial = healthIsTrial || updaterStatus.releaseChannel === "trial";
  const currentThemeObj = THEME_OPTIONS.find(t => t.id === theme) || THEME_OPTIONS[0];
  const engineStatusLabel = backendOnline
    ? `本地引擎就绪 · 实时库 (${counts.all})`
    : bootingEngine ? "正在启动引擎…" : "本地引擎未连接";

  const openLedgerProject = (id: string) => {
    setFilterQuery("");
    setSelectedTopic("全部课题");
    setRegion("all");
    setOnlyActive(false);
    setSelectedId(id);
    setLedgerDetailOpen(true);
    setLayout("ledger");
  };

  const openResearchProject = ({ id, name }: IntelligenceRecord) => {
    setResearchProject({ id, name });
    setFolioView("research");
    setLayout("folio");
  };

  const openDiligence = (target: { id?: string; query?: string }) => {
    setDiligenceTarget(target);
    setLayout("diligence");
  };

  const openDiligenceRecord = ({ id, name }: IntelligenceRecord) => openDiligence({ id, query: name });

  const ledgerVisible = layout === "ledger" && ledgerDetailOpen;
  const folioVisible = layout === "folio" && folioView === "archive";
  const discoveryVisible = DISCOVERY_NAV.some(item => item.id === layout);

  return (
    <div className="h-screen flex flex-col bg-[var(--pv-bg)] text-[var(--pv-text)] overflow-hidden select-none sm:select-auto">
      {/* ====================================================================
          ROW 1: Ultra-Clean Minimalist Top Bar (Brand + Essential Window Actions)
         ==================================================================== */}
      <header
        className={`macos-drag px-3 py-2.5 sm:px-5 bg-[var(--pv-bg-elevated)] border-b border-[var(--pv-border)] flex items-center justify-between gap-2 shrink-0 ${
          nativeShell ? "pl-20" : ""
        }`}
      >
        <div className="macos-no-drag flex items-center gap-2.5">
          <ProofVaultLogo className="w-6 h-6 shrink-0" />
          <h1 className="text-xs sm:text-sm font-bold tracking-tight whitespace-nowrap text-[var(--pv-text)]">
            ProofVault · 证源库
          </h1>
          <span className={`text-xs text-[var(--pv-text-muted)] ${isTrial ? "" : "hidden sm:inline-block"}`}>
            {isTrial ? `${appVersion} 试用版` : `v${appVersion} · 本地公开证据尽调`}
          </span>
        </div>

        <div className="macos-no-drag flex items-center gap-2">
          {/* Discreet Engine Status Pill (also satisfies native shell readiness probe) */}
          <button
            type="button"
            onClick={() => refreshFromBackend()}
            title={`${engineStatusLabel} · 点击刷新`}
            aria-label={engineStatusLabel}
            className="shrink-0 px-2.5 py-1 rounded-lg bg-[var(--pv-surface)] border border-[var(--pv-border)] text-xs text-[var(--pv-text-muted)] hover:text-[var(--pv-text)] inline-flex items-center gap-1.5 mono tabular"
          >
            <span
              className="w-1.5 h-1.5 rounded-full inline-block"
              style={{ backgroundColor: backendOnline ? "var(--pv-verified-fg)" : "#D97706" }}
            />
            <span className="hidden sm:inline">{engineStatusLabel}</span>
          </button>

          {!isTrial && updaterStatus.updateAvailable ? (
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
            <span className="whitespace-nowrap">设置</span>
          </button>
        </div>
      </header>

      <nav
        aria-label="主导航"
        className="px-3 sm:px-5 py-2 bg-[var(--pv-surface-subtle)] border-b border-[var(--pv-border)] flex flex-wrap items-center gap-1.5 text-xs shrink-0"
      >
        {PRIMARY_NAV.map(({ id, label, icon: Icon }) => {
          const selected = layout === id || (id === "daily" && discoveryVisible);
          return (
          <button
            key={id}
            type="button"
            aria-current={selected ? "page" : undefined}
            onClick={() => {
              if (id === "diligence" && layout !== "diligence") setDiligenceTarget(null);
              setLayout(id);
            }}
            className={`px-2.5 sm:px-3 py-2 rounded-lg font-semibold inline-flex items-center gap-1.5 whitespace-nowrap transition-colors ${
              selected
                ? "bg-[var(--pv-primary)] text-[var(--pv-primary-fg)]"
                : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface)] hover:text-[var(--pv-text)]"
            }`}
          >
            <Icon className="w-3.5 h-3.5" />
            {label}
          </button>
          );
        })}
      </nav>

      {discoveryVisible && (
        <nav aria-label="线索发现视图" className="flex shrink-0 flex-wrap gap-2 border-b border-[var(--pv-border)] px-4 py-2 text-sm sm:px-5">
          {DISCOVERY_NAV.map(({ id, label }) => <button key={id} type="button" aria-pressed={layout === id}
            onClick={() => { if (id === "ledger") setLedgerDetailOpen(false); setLayout(id); }}
            className={`rounded-lg px-3 py-1.5 font-semibold focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)] ${layout === id
              ? "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)]"
              : "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface-subtle)]"}`}>{label}</button>)}
        </nav>
      )}

      {layout === "folio" && (
        <nav aria-label="档案册视图" className="flex shrink-0 flex-wrap gap-2 border-b border-[var(--pv-border)] px-4 py-2 text-sm sm:px-5">
          {(Object.keys(FOLIO_NAV) as FolioView[]).map(view => (
            <button
              key={view}
              type="button"
              aria-pressed={folioView === view}
              onClick={() => {
                setResearchProject(null);
                setFolioView(view);
              }}
              className={
                "rounded-lg px-3 py-1.5 font-semibold focus-visible:outline-2 focus-visible:outline-[var(--pv-primary)] " +
                (folioView === view ? "bg-[var(--pv-primary-soft)] text-[var(--pv-primary-soft-fg)]" :
                  "text-[var(--pv-text-secondary)] hover:bg-[var(--pv-surface-subtle)]")
              }
            >
              {FOLIO_NAV[view]}
            </button>
          ))}
        </nav>
      )}

      {ledgerVisible || folioVisible ? (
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

          <div className="flex flex-wrap items-center gap-2">
            <DisciplineToggle enabled={showAllDisciplines} onChange={setShowAllDisciplines} />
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
              仅看确认赛后活跃
            </button>
          </div>
        </div>
      ) : null}

      {notice && (
        <div role="alert" className="px-5 py-2 text-xs bg-[var(--pv-surface)] flex justify-between">
          {notice}<button onClick={() => setNotice("")}>关闭提示</button>
        </div>
      )}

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

      {layout === "diligence" ? (
        <WorkspaceView mode="diligence" backendOnline={backendOnline} seed={diligenceTarget}
          onOpenDiligence={(id, query) => openDiligence({ id, query })} />
      ) : layout === "daily" ? (
        <DailyContentView
          sectionFilter={dailySection}
          onSectionChange={setDailySection}
          viewRegion={dailyViewRegion}
          onViewRegionChange={setDailyViewRegion}
          records={allPool}
          backendOnline={backendOnline}
          settings={settings}
          collecting={collecting}
          onRequestSectionUpdate={handleRequestSectionUpdate}
          onOpenGenerationSettings={() => setModalTab("content")}
          onQuickSearch={query => {
            setSearchSeed(query);
            setLedgerDetailOpen(false);
            setLayout("ledger");
          }}
          showAllDisciplines={showAllDisciplines}
          onShowAllDisciplines={setShowAllDisciplines}
          refreshTrigger={refreshTrigger}
          earlyResearch={earlyResearch}
          onEarlyResearchChange={setEarlyResearch}
          onDiligence={openDiligence}
        />
      ) : layout === "ledger" ? (
        <>
          <div className={ledgerVisible ? "hidden" : "contents"}>
            <LiveSearchView
              initialQuery={searchSeed}
              backendOnline={backendOnline}
              onOpenProject={openLedgerProject}
              earlyResearch={earlyResearch}
              onEarlyResearchChange={setEarlyResearch}
              onDiligence={openDiligence}
              onImported={async () => {
                await refreshFromBackend();
              }}
            />
          </div>
          {ledgerVisible && (
            <>
              <div className="px-5 py-2 border-b border-[var(--pv-border)] bg-[var(--pv-bg-elevated)] text-xs">
                <button
                  type="button"
                  onClick={() => setLedgerDetailOpen(false)}
                  className="text-[var(--pv-link)] hover:underline font-semibold"
                >
                  ← 返回搜索结果
                </button>
              </div>
              <AuditLedgerView
                records={displayedRecords}
                selectedId={selectedId}
                onSelect={setSelectedId}
                compareIds={compareIds}
                onToggleCompare={handleToggleCompare}
                onSaveNotes={handleSaveNotes}
                backendOnline={backendOnline}
                onOpenGlobalAudit={() => setLayout("audit")}
                onOpenResearch={openResearchProject}
                onOpenDiligence={openDiligenceRecord}
              />
            </>
          )}
        </>
      ) : layout === "folio" ? (
        folioVisible ? (
          <ArchivalFolioView
            records={displayedRecords}
            onSelectToLedger={openLedgerProject}
            compareIds={compareIds}
            onToggleCompare={handleToggleCompare}
            onOpenResearch={backendOnline ? openResearchProject : undefined}
            onOpenDiligence={backendOnline ? openDiligenceRecord : undefined}
          />
        ) : folioView === "research" ? (
          <ResearchView
            backendOnline={backendOnline}
            refreshTrigger={refreshTrigger}
            project={researchProject}
            onClearProject={() => setResearchProject(null)}
            onOpenProject={openLedgerProject}
            onRefreshed={refreshFromBackend}
            showAllDisciplines={showAllDisciplines}
            onShowAllDisciplines={setShowAllDisciplines}
          />
        ) : (
          <WorkspaceView
            mode="watchlist"
            backendOnline={backendOnline}
            seed={null}
            onOpenDiligence={(id, query) => openDiligence({ id, query })}
          />
        )
      ) : layout === "audit" ? (
        <RunAuditView backendOnline={backendOnline} />
      ) : (
        <GithubLeaderboardView
          records={allPool}
          backendOnline={backendOnline}
          autoRefreshMinutes={settings.githubLeaderboardAutoMinutes}
          onChangeAutoRefresh={handleChangeLeaderboardInterval}
          onDeepDiveRepo={async repoUrl => {
            if (!backendOnline) throw new Error("连接本地引擎后可抓取并保存仓库。");
            const project = await createManualProject({ url: repoUrl, region: "global", topic: "GitHub 开源" });
            await refreshFromBackend();
            openLedgerProject(project.id);
          }}
        />
      )}

      {ledgerVisible || folioVisible ? (
        <ComparisonTray
          comparedRecords={comparedRecords}
          onRemove={handleToggleCompare}
          onClear={() => setCompareIds([])}
          onExport={fmt =>
            exportRecordsFile(comparedRecords, fmt, backendOnline, {
              language: settings.outputLanguage,
              auditDefaultExpanded: settings.auditDefaultExpanded
            }).catch(err => setNotice(`对比导出失败：${err.message}`))
          }
        />
      ) : null}

      {pendingConfirmSection && <UpdateConfirmModal
        openSection={pendingConfirmSection}
        settings={settings}
        onCancel={() => setPendingConfirmSection(null)}
        onConfirm={async ({ section, customTopicQuery, regionScope, disableFutureConfirm }) => {
          setPendingConfirmSection(null);
          if (disableFutureConfirm) {
            await handleSaveSettings({ confirmBeforeUpdate: false }).catch(() => null);
          }
          await executeSectionUpdate(section, customTopicQuery, regionScope);
        }}
      />}

      {/* Unified Settings Modal */}
      <SettingsAndManualModal
        openTab={modalTab}
        onClose={() => setModalTab(null)}
        backendOnline={backendOnline}
        appVersion={appVersion}
        isTrial={isTrial}
        schedules={schedules}
        onToggleSchedule={async (id, enabled) => {
          if (!backendOnline) throw new Error("连接本地引擎后可修改规则。");
          const updated = await toggleScheduleRule(id, enabled);
          setSchedules(prev => prev.map(s => s.id === id ? updated : s));
        }}
        onAddSchedule={async rule => {
          if (!backendOnline) throw new Error("连接本地引擎后可保存规则。");
          const created = await createScheduleRule(rule);
          setSchedules(prev => [...prev, created]);
        }}
        onRunScheduleNow={async rule => {
          if (!backendOnline) throw new Error("连接本地引擎后可执行规则。");
          try {
            await runScheduleNow(rule.id, setJobProgress);
          } catch (error) {
            if (error instanceof CollectProgressUnavailableError) setJobProgress(null);
            throw error;
          }
          await refreshFromBackend();
        }}
        onManualSubmit={async payload => {
          if (!backendOnline) {
            throw new Error("当前内置引擎未连接，无法执行实时网页抓取。");
          }
          await createManualProject(payload);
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
