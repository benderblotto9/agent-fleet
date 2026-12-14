import assert from "node:assert/strict";
import { test } from "node:test";

import { URLS_REFUSED_FOR, loadTool, mockFetch } from "./helpers.mjs";
import { MAX_PAGE_BYTES, MAX_TEXT_CHARS, USER_AGENT } from "../../worker/extensions/web-fetch/policy.js";

const ROBOTS = "https://github.com/robots.txt";
const PAGE = "https://github.com/a/b";
const openRobots = () => new Response("User-agent: *\nDisallow: /private\n");
const reply = (body, type = "text/html", headers = {}) => () =>
  new Response(body, { headers: { "content-type": type, ...headers } });
const run = (tool, url) => tool.execute("id", { url }, undefined);

test("reads robots.txt first, then returns the page text with its source", async (t) => {
  const tool = await loadTool("web-fetch");
  const calls = mockFetch(t, { [ROBOTS]: openRobots, [PAGE]: reply("<p>Hello</p>") });
  const result = await run(tool, PAGE);
  assert.equal(tool.name, "web_fetch");
  assert.equal(result.content[0].text, `Source: ${PAGE}\n\nHello`);
  assert.deepEqual(calls.map((c) => c.url), [ROBOTS, PAGE]);
  const { init } = calls[1];
  assert.equal(init.method, "GET");
  assert.equal(init.redirect, "error");
  assert.equal(init.headers["User-Agent"], USER_AGENT);
});

test("refused URLs cause no request at all", async (t) => {
  const tool = await loadTool("web-fetch");
  const calls = mockFetch(t, {});
  for (const url of [...URLS_REFUSED_FOR("github.com"), undefined]) {
    await assert.rejects(run(tool, url), undefined, String(url));
  }
  assert.equal(calls.length, 0);
});

test("a page that robots.txt disallows is never requested", async (t) => {
  const tool = await loadTool("web-fetch");
  const calls = mockFetch(t, { [ROBOTS]: openRobots });
  await assert.rejects(run(tool, "https://github.com/private/x"), /disallowed by robots/);
  assert.deepEqual(calls.map((c) => c.url), [ROBOTS]);
});

test("the query string counts when robots.txt is checked", async (t) => {
  const tool = await loadTool("web-fetch");
  mockFetch(t, { [ROBOTS]: () => new Response("User-agent: *\nDisallow: /*?secret=\n") });
  await assert.rejects(run(tool, `${PAGE}?secret=1`), /disallowed by robots/);
});

test("an unreadable robots.txt blocks the page", async (t) => {
  const tool = await loadTool("web-fetch");
  const calls = mockFetch(t, { [ROBOTS]: () => { throw new TypeError("network down"); } });
  await assert.rejects(run(tool, PAGE), /could not be read; denied/);
  assert.equal(calls.length, 1);
});

test("robots.txt is fetched once per host", async (t) => {
  const tool = await loadTool("web-fetch");
  const calls = mockFetch(t, { [ROBOTS]: openRobots, [PAGE]: reply("hi") });
  await run(tool, PAGE);
  await run(tool, PAGE);
  assert.equal(calls.filter((c) => c.url === ROBOTS).length, 1);
});

test("the eleventh fetch in a minute is refused without a request", async (t) => {
  t.mock.timers.enable({ apis: ["Date"] });
  const tool = await loadTool("web-fetch");
  const calls = mockFetch(t, { [ROBOTS]: openRobots, [PAGE]: reply("hi") });
  for (let i = 0; i < 10; i++) await run(tool, PAGE);
  const before = calls.length;
  await assert.rejects(run(tool, PAGE), /rate limit reached/);
  assert.equal(calls.length, before);
  t.mock.timers.tick(60_000);
  await run(tool, PAGE);
});

test("error statuses, non-text and oversized pages are refused", async (t) => {
  const cases = [
    [() => new Response("secret detail", { status: 500 }), /^Error: page returned HTTP 500$/],
    [reply("PNG", "image/png"), /is not text/],
    [reply("small", "text/plain", { "content-length": String(MAX_PAGE_BYTES + 1) }), /larger than/],
    [reply("x".repeat(MAX_PAGE_BYTES + 1), "text/plain"), /larger than/],
  ];
  for (const [page, expected] of cases) {
    const tool = await loadTool("web-fetch");
    mockFetch(t, { [ROBOTS]: openRobots, [PAGE]: page });
    await assert.rejects(run(tool, PAGE), expected);
    t.mock.restoreAll();
  }
});

test("plain text is capped too", async (t) => {
  const tool = await loadTool("web-fetch");
  mockFetch(t, { [ROBOTS]: openRobots, [PAGE]: reply("x".repeat(MAX_TEXT_CHARS + 50), "text/plain") });
  const { content } = await run(tool, PAGE);
  assert.equal(content[0].text.length, `Source: ${PAGE}\n\n`.length + MAX_TEXT_CHARS);
});
