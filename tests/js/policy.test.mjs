import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { URLS_REFUSED_FOR } from "./helpers.mjs";
import * as p from "../../worker/extensions/web-fetch/policy.js";

const fixture = (name) => readFileSync(new URL(`../fixtures/${name}`, import.meta.url), "utf8");

// --- allowlist -------------------------------------------------------------------------

test("every allowlisted host passes over https", () => {
  for (const host of p.ALLOWED_HOSTS) {
    assert.equal(p.checkAllowed(`https://${host}/a?b=c`).hostname, host);
    p.checkAllowed(`https://${host.toUpperCase()}:443/`);
  }
});

for (const url of URLS_REFUSED_FOR("github.com")) {
  test(`refuses ${JSON.stringify(url)}`, () => assert.throws(() => p.checkAllowed(url)));
}

// --- robots.txt rules ------------------------------------------------------------------

// tests/test_robots.py runs the same cases against tools/robots.py.
for (const c of JSON.parse(fixture("robots_cases.json"))) {
  test(`robots: ${c.name}`, () => {
    assert.equal(p.isAllowed(p.parseRobots(c.robots), c.path), c.allowed);
  });
}

test("real github robots.txt: named AI crawler groups are not selected for us", () => {
  const groups = p.parseRobots(fixture("github_robots.txt"));
  const named = groups.filter((g) => g.agents.some((a) => a === "gptbot" || a === "claudebot"));
  assert.ok(named.length > 0);
  assert.deepEqual(p.pickGroup(groups).agents, ["*"]);
});

// --- robots.txt decision ---------------------------------------------------------------

const decide = (host, status, body = "", path = "/x") => p.decideRobots(host, path, { status, body }).allowed;

test("robots.txt decision by status", () => {
  assert.equal(decide("github.com", null), false, "unreadable is denied");
  assert.equal(decide("github.com", 404), true, "4xx means no rules");
  assert.equal(decide("github.com", 500), false, "server error is denied");
  assert.equal(decide("github.com", 301), false, "redirect is denied");
  assert.equal(decide("github.com", 200, "User-agent: *\nDisallow: /x"), false);
  assert.equal(decide("github.com", 200, "User-agent: *\nDisallow: /y"), true);
});

test("the no-rules exception covers only listed hosts and only server errors", () => {
  assert.deepEqual([...p.NO_RULES_HOSTS], ["wttr.in"]);
  assert.equal(decide("wttr.in", 500), true);
  assert.equal(decide("WTTR.in", 500), true);
  assert.equal(decide("sub.wttr.in", 500), false);
  assert.equal(decide("wttr.in", null), false, "a network failure is still denied");
  assert.equal(decide("wttr.in", 200, "User-agent: *\nDisallow: /x"), false, "real rules still apply");
});

// --- fetching robots.txt ---------------------------------------------------------------

test("fetchRobots asks over https, refuses redirects and names itself", async () => {
  let seen;
  const result = await p.fetchRobots("github.com", async (url, init) => {
    seen = { url, init };
    return new Response("User-agent: *");
  });
  assert.deepEqual(result, { status: 200, body: "User-agent: *" });
  assert.equal(seen.url, "https://github.com/robots.txt");
  assert.equal(seen.init.redirect, "error");
  assert.equal(seen.init.headers["User-Agent"], p.USER_AGENT);
});

test("fetchRobots reports errors without a body", async () => {
  const withReply = (reply) => p.fetchRobots("github.com", reply);
  assert.deepEqual(await withReply(async () => new Response("oops", { status: 503 })), { status: 503, body: "" });
  assert.deepEqual(await withReply(async () => { throw new TypeError("redirect"); }), { status: null, body: "" });
  const big = "x".repeat(p.MAX_ROBOTS_BYTES + 1);
  assert.deepEqual(await withReply(async () => new Response(big)), { status: null, body: "" });
});

// --- rate limit ------------------------------------------------------------------------

test("rate limiter caps calls in a sliding minute", () => {
  let now = 0;
  const limiter = new p.RateLimiter(2, () => now);
  assert.equal(limiter.tryTake(), true);
  now = 30_000;
  assert.equal(limiter.tryTake(), true);
  assert.equal(limiter.tryTake(), false);
  now = 59_999;
  assert.equal(limiter.tryTake(), false);
  now = 60_000; // only the first call has aged out
  assert.equal(limiter.tryTake(), true);
  assert.equal(limiter.tryTake(), false);
});

// --- text extraction -------------------------------------------------------------------

test("htmlToText keeps text and drops markup, scripts, styles and comments", () => {
  const html =
    "<style>.a{}</style><!-- hidden --><h1>Title</h1><p>One &amp; <b>two</b></p>" +
    "<script type='x'>steal()</script><div>&#65;&#x42; &unknown;</div>";
  assert.equal(p.htmlToText(html), "Title\nOne & two\nAB &unknown;");
});

test("htmlToText survives out-of-range entities and caps its output", () => {
  assert.equal(p.htmlToText("a&#99999999;b&#0;c"), "a b c");
  assert.equal(p.htmlToText("x".repeat(p.MAX_TEXT_CHARS + 50)).length, p.MAX_TEXT_CHARS);
});

test("isTextual accepts text types only", () => {
  for (const ok of ["text/html; charset=utf-8", "TEXT/PLAIN", "application/json", "application/xml"]) {
    assert.equal(p.isTextual(ok), true, ok);
  }
  for (const bad of ["image/png", "application/octet-stream", "application/pdf", "", null]) {
    assert.equal(p.isTextual(bad), false, String(bad));
  }
});
