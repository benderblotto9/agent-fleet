// Policy for web_fetch: allowlist, robots.txt, rate limit, and text extraction.
// Pure functions where possible, so they can be tested without the network.
//
// Rules:
//   * HTTPS only, allowlisted host, no credentials, no custom port.
//   * Redirects are refused. A redirect could move the request to an unlisted host.
//   * robots.txt is read before every host's first fetch, with the honest User-Agent.
//       - 200: apply the rules for our token, else "*".
//       - 4xx: no rules apply.
//       - 5xx, network error, or oversized: DENIED, unless the host is in noRulesHosts.
//   * A per-minute request cap applies across all fetches in one job.

export const USER_AGENT = "agent-fleet/0.1 (+https://github.com/benderblotto9/agent-fleet)";
export const AGENT_TOKEN = "agent-fleet";
export const MAX_ROBOTS_BYTES = 512 * 1024;
export const MAX_PAGE_BYTES = 1024 * 1024;
export const MAX_TEXT_CHARS = 20000;

export const ALLOWED_HOSTS = new Set(["1f916.ai", "github.com", "wttr.in"]);
// Operator decision (see config/example.yaml): robots.txt 5xx means no rules, for these hosts.
export const NO_RULES_HOSTS = new Set(["wttr.in"]);

export function checkAllowed(url) {
  const u = new URL(url);
  if (u.protocol !== "https:") throw new Error("only https is allowed");
  if (u.username || u.password) throw new Error("URLs with credentials are not allowed");
  if (u.port && u.port !== "443") throw new Error("non-standard ports are not allowed");
  if (!ALLOWED_HOSTS.has(u.hostname.toLowerCase())) {
    throw new Error(`host '${u.hostname}' is not on the allowlist`);
  }
  return u;
}

// --- robots.txt ------------------------------------------------------------------------

export function parseRobots(text) {
  const groups = [];
  let current = null;
  let lastWasAgent = false;
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.split("#")[0].trim();
    if (!line || !line.includes(":")) continue;
    const idx = line.indexOf(":");
    const name = line.slice(0, idx).trim().toLowerCase();
    const value = line.slice(idx + 1).trim();
    if (name === "user-agent") {
      if (!current || !lastWasAgent) {
        current = { agents: [], rules: [] };
        groups.push(current);
      }
      current.agents.push(value.toLowerCase());
      lastWasAgent = true;
      continue;
    }
    lastWasAgent = false;
    if (!current) continue;
    if (name === "allow" || name === "disallow") {
      if (value === "") {
        // An empty Disallow means nothing is disallowed; keep it as an allow-everything rule.
        if (name === "disallow") current.rules.push({ kind: "allow", pattern: "/" });
      } else {
        current.rules.push({ kind: name, pattern: value });
      }
    }
  }
  return groups;
}

// Rules for the most specific agent name that matches our token, else for "*".
// A file may repeat a name in several groups. Their rules are combined (RFC 9309, 2.2.1).
export function pickGroup(groups, token = AGENT_TOKEN) {
  const t = token.toLowerCase();
  let best = null;
  for (const g of groups) {
    for (const a of g.agents) {
      if (a !== "*" && t.includes(a) && (best === null || a.length > best.length)) best = a;
    }
  }
  const name = best ?? "*";
  const matching = groups.filter((g) => g.agents.includes(name));
  if (!matching.length) return null;
  return { agents: [name], rules: matching.flatMap((g) => g.rules) };
}

function patternToRegex(pattern) {
  const anchored = pattern.endsWith("$");
  const body = anchored ? pattern.slice(0, -1) : pattern;
  const escaped = body.replace(/[.+?^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*");
  return new RegExp("^" + escaped + (anchored ? "$" : ""));
}

export function isAllowed(groups, path, token = AGENT_TOKEN) {
  const group = pickGroup(groups, token);
  if (!group) return true;
  let bestLen = -1;
  let bestAllow = true;
  for (const rule of group.rules) {
    if (!patternToRegex(rule.pattern).test(path)) continue;
    const len = rule.pattern.length;
    if (len > bestLen || (len === bestLen && rule.kind === "allow")) {
      bestLen = len;
      bestAllow = rule.kind === "allow";
    }
  }
  return bestAllow;
}

// Fetch robots.txt for a host. Returns { status, body } or { status: null } on network failure.
export async function fetchRobots(host, fetchImpl = fetch) {
  try {
    const res = await fetchImpl(`https://${host}/robots.txt`, {
      redirect: "error",
      headers: { "User-Agent": USER_AGENT, Accept: "text/plain" },
      signal: AbortSignal.timeout(15000),
    });
    if (!res.ok) return { status: res.status, body: "" };
    const text = await res.text();
    if (Buffer.byteLength(text, "utf8") > MAX_ROBOTS_BYTES) return { status: null, body: "" };
    return { status: 200, body: text };
  } catch {
    return { status: null, body: "" };
  }
}

export function decideRobots(host, path, robots) {
  if (robots.status === null) return { allowed: false, reason: "robots.txt could not be read; denied" };
  if (robots.status >= 400 && robots.status < 500) {
    return { allowed: true, reason: `robots.txt returned ${robots.status}; no rules apply` };
  }
  if (robots.status !== 200) {
    if (NO_RULES_HOSTS.has(host.toLowerCase())) {
      return { allowed: true, reason: `robots.txt returned ${robots.status}; host is listed as having no rules` };
    }
    return { allowed: false, reason: `robots.txt returned ${robots.status}; denied` };
  }
  const groups = parseRobots(robots.body);
  return isAllowed(groups, path)
    ? { allowed: true, reason: "allowed by robots.txt" }
    : { allowed: false, reason: "disallowed by robots.txt" };
}

// --- rate limit ------------------------------------------------------------------------

export class RateLimiter {
  constructor(maxPerMinute, now = () => Date.now()) {
    this.max = maxPerMinute;
    this.now = now;
    this.stamps = [];
  }
  // Returns true and records the call if under the cap; false if the cap is reached.
  tryTake() {
    const t = this.now();
    this.stamps = this.stamps.filter((s) => t - s < 60000);
    if (this.stamps.length >= this.max) return false;
    this.stamps.push(t);
    return true;
  }
}

// --- text extraction -------------------------------------------------------------------

const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " " };

export function htmlToText(html) {
  let s = html
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<(script|style|noscript|template|svg)\b[^>]*>[\s\S]*?<\/\1\s*>/gi, " ")
    .replace(/<\/?(p|div|br|li|tr|h[1-6]|section|article|header|footer|pre)\b[^>]*>/gi, "\n")
    .replace(/<[^>]+>/g, " ");
  s = s.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (m, e) => {
    if (e[0] === "#") {
      const code = e[1].toLowerCase() === "x" ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
      return Number.isFinite(code) && code > 0 && code < 0x110000 ? String.fromCodePoint(code) : " ";
    }
    return ENTITIES[e.toLowerCase()] ?? m;
  });
  return s
    .split("\n")
    .map((line) => line.replace(/\s+/g, " ").trim())
    .filter(Boolean)
    .join("\n")
    .slice(0, MAX_TEXT_CHARS);
}

export function isTextual(contentType) {
  const ct = (contentType || "").toLowerCase();
  return ct.startsWith("text/") || ct.includes("json") || ct.includes("xml");
}
