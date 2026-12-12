import assert from "node:assert/strict";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { after, test } from "node:test";
import { createServer } from "vite";

const vite = await createServer({ configFile: false, appType: "custom", optimizeDeps: { noDiscovery: true },
  server: { middlewareMode: true, hmr: false, ws: false, watch: null } });
after(() => vite.close());

test("decision dates preserve granularity and put seconds-only precision in the tooltip", async () => {
  const { BusinessDate, businessDate, ProjectEvidenceDates } = await vite.ssrLoadModule("/src/components/ProjectEvidenceDates.tsx");
  assert.equal(businessDate("2026"), "2026 年");
  assert.equal(businessDate("2026-09"), "2026-09");
  assert.equal(businessDate("imprecise"), "待核验");
  const now = new Date(2026, 11, 12, 12);
  const actual = renderToStaticMarkup(createElement(BusinessDate, {
    value: "2026-12-10T00:31:57.190509Z", intent: "activity", now
  }));
  assert.match(actual, /title="[^"]*2026-12-10 00:31:57 UTC"[^>]*>[23] 天前/);
  assert.doesNotMatch(actual, /190509|T00:31:57/);
  const capture = renderToStaticMarkup(createElement(BusinessDate, { value: "2026-12-12", intent: "capture", now: new Date(2026, 11, 12) }));
  assert.match(capture, /今日新收录/);
  const dates = renderToStaticMarkup(createElement(ProjectEvidenceDates, {
    eventDate: "2025-09-10", firstCapturedAt: "2025-09-11", latestActivityAt: "2025-09-12"
  }));
  assert.match(dates, /获奖\/发布日.*2025-09-10.*最近开发活动.*2025-09-12.*首次捕获日.*2025-09-11/);
});

test("feed dates omit unknown activity while reports retain it and measured zeros remain visible", async () => {
  const { ArticleEvidenceDates, ProjectEvidenceDates } = await vite.ssrLoadModule("/src/components/ProjectEvidenceDates.tsx");
  const render = (props) => renderToStaticMarkup(createElement(ProjectEvidenceDates, props));
  assert.match(render({}), /最近开发活动.*待核验/);
  assert.doesNotMatch(render({ compact: true, firstCapturedAt: "2025-01-01" }), /最近开发活动|待核验/);
  assert.match(render({ compact: true, activityObservedAt: "2025-01-01", commits30d: 0 }), /近 30 日提交.*>0</);
  const paper = renderToStaticMarkup(createElement(ArticleEvidenceDates, { publishedAt: "2025-01-01" }));
  assert.match(paper, /发布日期.*2025-01-01/);
  assert.doesNotMatch(paper, /获奖|开发活动/);
});
