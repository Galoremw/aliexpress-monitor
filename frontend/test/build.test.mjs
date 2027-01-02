import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

test("static demo source includes hash routes and backend-not-configured state", async () => {
  const html = await readFile(new URL("../src/index.html", import.meta.url), "utf8");
  const app = await readFile(new URL("../src/app.js", import.meta.url), "utf8");
  assert.match(html, /__PAGES_BASE__/);
  assert.match(app, /Backend 尚未配置/);
  assert.match(app, /api\/collection\/status\/today/);
  assert.match(app, /api\/products\/\$\{id\}\/snapshots/);
  assert.match(app, /api\/browser-collection\/runs\/today/);
  assert.match(app, /ensure-browser/);
  assert.match(app, /#\/stores/);
});

test("selection qualification console exposes rules, seven-day evidence, and handoff state", async () => {
  const app = await readFile(new URL("../src/app.js", import.meta.url), "utf8");
  assert.match(app, /#\/selection/);
  assert.match(app, /api\/selection-qualification\/rule/);
  assert.match(app, /api\/selection-qualification\/candidates/);
  assert.match(app, /api\/selection-qualification\/evaluate/);
  assert.match(app, /daily_values/);
  assert.match(app, /handoff_status/);
});

test("managed orders page exposes GSP sync, session guidance, and cost metrics", async () => {
  const html = await readFile(new URL("../src/index.html", import.meta.url), "utf8");
  const app = await readFile(new URL("../src/app.js", import.meta.url), "utf8");
  assert.match(html, /#\/orders/);
  assert.match(app, /api\/managed-orders\/sync/);
  assert.match(app, /api\/managed-orders\/status/);
  assert.match(app, /同步速卖通后台订单/);
  assert.match(app, /待匹配成本/);
});
