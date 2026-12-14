import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { loadTool, mockFetch } from "./helpers.mjs";
import { USER_AGENT } from "../../worker/extensions/web-fetch/policy.js";

const TAVILY = "https://api.tavily.com/search";
const KEY = "test-key-not-real";
const tool = await loadTool("web-search");
const run = (params) => tool.execute("id", params, undefined);
const results = (...items) => () => new Response(JSON.stringify({ results: items }));

beforeEach(() => {
  process.env.TAVILY_API_KEY = KEY;
});

test("sends one bounded request to Tavily with the key only in the header", async (t) => {
  const calls = mockFetch(t, { [TAVILY]: results() });
  const out = await run({ query: "  weather   in  London " });
  assert.equal(tool.name, "web_search");
  assert.equal(out.content[0].text, "No results.");
  assert.equal(calls.length, 1);
  const { init } = calls[0];
  assert.equal(init.method, "POST");
  assert.equal(init.redirect, "error");
  assert.equal(init.headers.Authorization, `Bearer ${KEY}`);
  assert.equal(init.headers["User-Agent"], USER_AGENT);
  assert.deepEqual(JSON.parse(init.body), { query: "weather in London", max_results: 5, include_answer: false });
});

test("bad input or a missing key causes no request", async (t) => {
  const calls = mockFetch(t, {});
  await assert.rejects(run({ query: "   " }), /empty/);
  await assert.rejects(run({}), /empty/);
  await assert.rejects(run({ query: "x".repeat(401) }), /longer/);
  await assert.rejects(run({ query: "q", max_results: 0 }), /max_results/);
  await assert.rejects(run({ query: "q", max_results: 11 }), /max_results/);
  delete process.env.TAVILY_API_KEY;
  await assert.rejects(run({ query: "q" }), /TAVILY_API_KEY is not set/);
  assert.equal(calls.length, 0);
});

test("results are cleaned, capped, and dropped when they have no URL", async (t) => {
  mockFetch(t, {
    [TAVILY]: results(
      { title: " A  title ", url: "https://wttr.in/x", content: "line\none" },
      { title: "no url", url: "", content: "x" },
      { title: "t".repeat(900), url: "https://x.example", content: "c".repeat(5000) }
    ),
  });
  const out = await run({ query: "q" });
  assert.equal(out.details.count, 2);
  assert.equal(
    out.content[0].text,
    `1. A title\n   https://wttr.in/x\n   line one\n\n2. ${"t".repeat(300)}\n   https://x.example\n   ${"c".repeat(1200)}`
  );
});

test("errors never include the response body or the key", async (t) => {
  const cases = [
    [() => new Response(`bad key ${KEY}`, { status: 401 }), "search API returned HTTP 401"],
    [() => new Response(`<html>${KEY}</html>`), "search response is not valid JSON"],
    [() => new Response("x".repeat(256 * 1024 + 1)), "search response is larger than the allowed size"],
  ];
  for (const [response, message] of cases) {
    mockFetch(t, { [TAVILY]: response });
    await assert.rejects(run({ query: "q" }), { message });
    t.mock.restoreAll();
  }
});
