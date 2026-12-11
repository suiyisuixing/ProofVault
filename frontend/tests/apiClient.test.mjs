import assert from "node:assert/strict";
import { after, test } from "node:test";
import { createServer } from "vite";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

const vite = await createServer({
  configFile: false,
  appType: "custom",
  optimizeDeps: { noDiscovery: true },
  server: { middlewareMode: true, hmr: false, watch: null }
});
after(() => vite.close());
const { CollectProgressUnavailableError, createManualProject, exportRecordsFile, fetchRawSnapshot, runScheduleNow, startCollectJob, updateSettings } =
  await vite.ssrLoadModule("/src/services/apiClient.ts");

const base = "http://127.0.0.1:18765/api/v1";
const job = { mode: "radar", region: "cn", query: "", maxItems: 2, sections: ["awards"], language: "zh" };

function stubGlobal(t, key, value) {
  const previous = Object.getOwnPropertyDescriptor(globalThis, key);
  Object.defineProperty(globalThis, key, { value, configurable: true });
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, key, previous);
    else delete globalThis[key];
  });
}

function streamEvents(t, events) {
  const streams = [];
  stubGlobal(t, "EventSource", class extends EventTarget {
    closed = false;
    constructor(url) {
      super();
      this.url = url;
      streams.push(this);
      queueMicrotask(() => {
        for (const event of events) {
          if (!this.closed) this.onmessage({ data: JSON.stringify(event) });
        }
      });
    }
    close() { this.closed = true; }
  });
  return streams;
}

function watchSavedFiles(t) {
  const saved = [];
  stubGlobal(t, "window", {
    __PROOFVAULT_API_BASE__: base,
    webkit: { messageHandlers: { saveFile: { postMessage: file => saved.push(file) } } }
  });
  return saved;
}

const settings = { aiProviderMode: "local_only", localLlmModel: "fixture", outputLanguage: "en" };
for (const [name, method, path, payload, send] of [
  ["collection", "POST", "/collect/jobs", job, () => startCollectJob(job, () => {})],
  ["manual entry", "POST", "/projects/manual", { url: "invalid", region: "auto" },
    () => createManualProject({ url: "invalid", region: "auto" })],
  ["settings", "PUT", "/settings", settings, () => updateSettings(settings)]
]) {
  test(`${name} sends the selected fields once and reports a 422 validation error`, async t => {
    const request = t.mock.method(globalThis, "fetch", async () =>
      Response.json({ detail: [{ msg: "选项验证失败" }] }, { status: 422 }));
    await assert.rejects(send(), /选项验证失败/);
    assert.equal(request.mock.callCount(), 1);
    const [url, options] = request.mock.calls[0].arguments;
    assert.equal(url, base + path);
    assert.equal(options.method, method);
    assert.deepEqual(JSON.parse(options.body), payload);
  });
}

test("a failed collection event closes the stream and rejects with the run's message", async t => {
  t.mock.method(globalThis, "fetch", async () => Response.json({ jobId: "job-1" }));
  const events = [
    { status: "running", message: "正在采集" },
    { status: "failed", message: "来源核验失败" }
  ];
  const streams = streamEvents(t, events);
  const received = [];
  await assert.rejects(startCollectJob(job, event => received.push(event)), /来源核验失败/);
  assert.deepEqual(received, events);
  assert.equal(streams.length, 1);
  assert.equal(streams[0].closed, true);
});

for (const status of ["done", "failed"]) {
  test(`a dropped progress stream resumes the same job and reports its ${status} result`, async t => {
    const post = t.mock.method(globalThis, "fetch", async () => Response.json({ jobId: "reconnect" }));
    const urls = [];
    stubGlobal(t, "EventSource", class extends EventTarget {
      constructor(url) {
        super();
        urls.push(url);
        queueMicrotask(() => {
          this.onopen();
          if (urls.length === 1) {
            this.onmessage({ lastEventId: "41", data: '{"status":"running","message":"working"}' });
            this.onerror();
          } else {
            this.onmessage({ lastEventId: "43", data: JSON.stringify({ status, message: "terminal marker" }) });
          }
        });
      }
      close() {}
    });
    const progress = [];
    const result = startCollectJob(job, event => progress.push(event.status));
    if (status === "done") assert.equal(await result, "reconnect");
    else await assert.rejects(result, /terminal marker/);
    assert.deepEqual(progress, ["running", status]);
    assert.equal(post.mock.callCount(), 1);
    assert.deepEqual(urls, ["0", "41"].map(id => base + "/collect/jobs/reconnect/stream?after=" + id));
  });
}

test("an unreachable progress endpoint returns an unknown outcome after bounded attempts", async t => {
  const post = t.mock.method(globalThis, "fetch", async () => Response.json({ jobId: "lost-job" }));
  const later = globalThis.setTimeout;
  t.mock.method(globalThis, "setTimeout", (callback, delay) => later(callback, Math.min(delay, 10)));
  const urls = [];
  stubGlobal(t, "EventSource", class extends EventTarget {
    constructor(url) { super(); urls.push(url); } // The handshake never returns.
    close() {}
  });
  await assert.rejects(startCollectJob(job, () => assert.fail("no server progress")), error =>
    error instanceof CollectProgressUnavailableError && error.jobId === "lost-job");
  assert.equal(post.mock.callCount(), 1);
  assert.equal(urls.length, 4);
  assert.equal(new Set(urls).size, 1);
});

test("running a schedule uses its rule ID and follows the returned job to completion", async t => {
  const request = t.mock.method(globalThis, "fetch", async () => Response.json({ jobId: "run 7" }));
  const events = [{ status: "done", message: "采集完成" }];
  const streams = streamEvents(t, events);
  const received = [];
  await runScheduleNow("radar/早班", event => received.push(event));
  assert.equal(request.mock.callCount(), 1);
  const [url, options] = request.mock.calls[0].arguments;
  assert.equal(url, base + "/schedules/" + encodeURIComponent("radar/早班") + "/run-now");
  assert.equal(options.method, "POST");
  assert.deepEqual(received, events);
  assert.equal(streams.length, 1);
  assert.equal(streams[0].url, base + "/collect/jobs/run%207/stream?after=0");
  assert.equal(streams[0].closed, true);
});

test("an online export error reports the server message and does not save a file", async t => {
  const saved = watchSavedFiles(t);
  const request = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ detail: "所选日期暂无归档" }, { status: 404 }));
  await assert.rejects(exportRecordsFile([], "markdown", true), /所选日期暂无归档/);
  assert.equal(request.mock.callCount(), 1);
  assert.deepEqual(saved, []);
});

test("an offline ZIP request reports that it needs the engine without fetching or saving", async t => {
  const saved = watchSavedFiles(t);
  const request = t.mock.method(globalThis, "fetch", async () => assert.fail("unexpected network request"));
  await assert.rejects(exportRecordsFile([], "zip", false), /ZIP.*本地引擎/);
  assert.equal(request.mock.callCount(), 0);
  assert.deepEqual(saved, []);
});

test("a successful ZIP export passes the server's binary encoding and filename to the native saver", async t => {
  const saved = watchSavedFiles(t);
  const file = { filename: "archive.zip", content: "UEs=", encoding: "base64" };
  t.mock.method(globalThis, "fetch", async () => Response.json({ ...file, mimeType: "application/zip" }));
  await exportRecordsFile([], "zip", true);
  assert.deepEqual(saved, [file]);
});

test("a historical snapshot requires the archived digest even if a legacy server returns newer text", async t => {
  const digest = "a".repeat(64);
  const url = "https://example.org/paper?q=revision";
  const fetch = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ snapshotMatch: "latest", latestText: "later revision" }));
  await assert.rejects(fetchRawSnapshot(url, digest), /快照版本/);
  const query = new URL(fetch.mock.calls[0].arguments[0]).searchParams;
  assert.equal(query.get("url"), url);
  assert.equal(query.get("sha256"), digest);
  fetch.mock.mockImplementation(async () =>
    Response.json({ snapshotMatch: "exact", snapshotSha256: digest, latestText: "original revision" }));
  assert.equal((await fetchRawSnapshot(url, digest)).latestText, "original revision");
});

test("trial status is explicit and older engines use the stable channel", async t => {
  const { checkBackendHealth, fetchUpdaterStatus } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const request = t.mock.method(globalThis, "fetch", async () =>
    Response.json({ status: "ok", version: "0.1", currentVersion: "0.1", releaseChannel: "trial" }));
  const health = await checkBackendHealth();
  assert.equal(health.version, "0.1");
  assert.equal(health.releaseChannel, "trial");
  assert.equal((await fetchUpdaterStatus()).releaseChannel, "trial");

  request.mock.mockImplementation(async () => Response.json({ status: "ok", version: "1.1.3" }));
  assert.equal((await checkBackendHealth()).releaseChannel, "stable");
  assert.equal((await fetchUpdaterStatus()).releaseChannel, "stable");
});

test("trial settings preserve saved update preferences and do not offer a public release", async () => {
  const { SettingsAndManualModal } = await vite.ssrLoadModule("/src/components/SettingsAndManualModal.tsx");
  const { createDefaultSettings, createDefaultUpdaterStatus } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const settings = Object.freeze({ ...createDefaultSettings(), autoUpdateCheck: true, autoUpdateDownload: true });
  const props = {
    openTab: "updater", appVersion: "0.1", backendOnline: true, schedules: [], settings,
    updaterStatus: { ...createDefaultUpdaterStatus(settings, "0.1"), updateAvailable: true, latestVersion: "1.1.3" }
  };
  const trial = renderToStaticMarkup(createElement(SettingsAndManualModal, { ...props, isTrial: true }));
  assert.match(trial, /ProofVault 0\.1 试用版/);
  assert.doesNotMatch(trial, /1\.1\.3|检查最新发版|一键拉取并更新/);
  const stable = renderToStaticMarkup(createElement(SettingsAndManualModal, { ...props, isTrial: false }));
  assert.match(stable, /检查最新发版/);
  assert.match(stable, /一键拉取并更新/);
});


test("model picker shows the actual official Flash mode while keeping the saved model option", async () => {
  const { QuickModelSelect } = await vite.ssrLoadModule("/src/components/QuickModelSelect.tsx");
  const settings = { aiProviderMode: "deepseek_only", deepseekModel: "deepseek-chat", hasDeepseekApiKey: true,
    deepseekBaseUrl: "https://api.deepseek.com/v1", deepseekCandidateModels: [], googleCandidateModels: [] };
  const render = deepseekBaseUrl => renderToStaticMarkup(createElement(QuickModelSelect, {
    settings: { ...settings, deepseekBaseUrl }, backendOnline: true, onSave: async () => {}, onOpenSettings() {}
  }));
  assert.match(render(settings.deepseekBaseUrl), /value="deepseek:deepseek-chat" selected="">deepseek-flash（非思考）/);
  assert.match(render("https://custom.example/v1"), /value="deepseek:deepseek-chat" selected="">deepseek-chat</);
});

test("live search posts query, scope and section with cancellation", async t => {
  const { searchLive } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const options = { query: "多模态 RAG", region: "global", section: "papers", limit: 40, forceRefresh: true };
  const expected = { query: options.query, expandedQueries: [options.query, "multimodal RAG"], items: [] };
  const request = t.mock.method(globalThis, "fetch", async () => Response.json(expected));
  const { signal } = new AbortController();
  assert.deepEqual(await searchLive(options, signal), expected);
  const [url, init] = request.mock.calls[0].arguments;
  assert.equal(url, base + "/search/live");
  assert.equal(init.method, "POST");
  assert.equal(init.signal, signal);
  assert.deepEqual(JSON.parse(init.body), options);
});

test("saved generation size remains compatible with older settings", async t => {
  const { fetchSettings } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const request = t.mock.method(globalThis, "fetch", async () => Response.json({ defaultRegionScope: "cn" }));
  assert.equal((await fetchSettings()).defaultUpdateMaxItems, 18);
  request.mock.mockImplementation(async () => Response.json({ defaultRegionScope: "cn", defaultUpdateMaxItems: 28 }));
  const loaded = await fetchSettings();
  assert.equal(loaded.defaultUpdateMaxItems, 28);
  assert.equal(loaded.defaultRegionScope, "cn");
});

test("daily reading filters keep both historical regions independent of the next update", async () => {
  const { filterDailyItems } = await vite.ssrLoadModule("/src/dailyReading.ts");
  const { DailyContentView } = await vite.ssrLoadModule("/src/components/DailyContentView.tsx");
  const { createDefaultSettings } = await vite.ssrLoadModule("/src/services/apiClient.ts");
  const settings = Object.freeze({ ...createDefaultSettings(), defaultRegionScope: "cn", enabledSections: ["github"] });
  const cn = { section: "papers", region: "cn" };
  const overseas = { section: "papers", region: "global" };
  const awards = { section: "awards", region: "cn" };
  const entries = [cn, overseas, awards];
  assert.deepEqual(filterDailyItems(entries, "all", "all"), entries);
  assert.deepEqual(filterDailyItems(entries, "papers", "all"), [cn, overseas]);
  assert.deepEqual(filterDailyItems(entries, "papers", "global"), [overseas]);

  const html = renderToStaticMarkup(createElement(DailyContentView, {
    sectionFilter: "papers", viewRegion: "global", records: [], backendOnline: true, settings
  }));
  assert.match(html, /每日内容分类/);
  assert.match(html, /aria-pressed="true"[^>]*>论文迭代 /);
  assert.match(html, /aria-pressed="true"[^>]*>只看国外 /);
  assert.match(html, /下次生成：仅国内/);
  assert.match(html, /更新论文迭代/);
  assert.equal(settings.defaultRegionScope, "cn");
});

test("primary navigation shows five peer destinations without daily classifications or settings tools", async t => {
  const { App } = await vite.ssrLoadModule("/src/App.tsx");
  stubGlobal(t, "localStorage", { getItem: () => null });
  const html = renderToStaticMarkup(createElement(App));
  const nav = html.match(/<nav aria-label="主导航"[^>]*>(.*?)<\/nav>/s)?.[1] ?? "";
  assert.equal((nav.match(/<button /g) ?? []).length, 5);
  assert.match(nav, /每日内容.*全网与库内搜索.*GitHub 实时排行榜.*双列卡片档案册.*运行审计记录/s);
  assert.doesNotMatch(nav, /论文迭代|比赛获奖|GitHub 开源|手工补录|Obsidian|更多/);
});
