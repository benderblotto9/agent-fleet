// Shared helpers. Nothing here, or in the tests, touches the network.
import { registerHooks } from "node:module";

// The extensions import `typebox`, which exists only where pi is installed. The schema is
// metadata for pi, so a stand-in is enough to load the real extension files.
const TYPEBOX = `data:text/javascript,${encodeURIComponent(
  "const any = () => ({}); export const Type = { Object: any, String: any, Number: any, Optional: any };"
)}`;
registerHooks({
  resolve: (specifier, context, next) =>
    specifier === "typebox" ? { url: TYPEBOX, shortCircuit: true } : next(specifier, context),
});

let loads = 0;

// Load a fresh copy of an extension (its own rate limiter and robots cache) and return its tool.
export async function loadTool(name) {
  const url = new URL(`../../worker/extensions/${name}/index.js?load=${++loads}`, import.meta.url);
  const tools = [];
  (await import(url)).default({ registerTool: (tool) => tools.push(tool) });
  if (tools.length !== 1) throw new Error(`expected one tool from ${name}, got ${tools.length}`);
  return tools[0];
}

// Replace global fetch for one test. `routes` maps a URL to a function that returns a Response.
// Any other URL fails the call. Returns the list of requests made.
export function mockFetch(t, routes) {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    calls.push({ url: String(url), init });
    const route = routes[String(url)];
    if (!route) throw new Error(`unexpected request to ${url}`);
    return route();
  });
  return calls;
}

export const URLS_REFUSED_FOR = (host) => [
  `http://${host}/`, // not https
  "https://evil.example/", // not on the list
  `https://${host}.evil.example/`, // lookalike suffix
  `https://evil-${host}/`, // lookalike prefix
  `https://${host}./`, // trailing dot is a different name
  `https://user:pw@${host}/`, // credentials
  `https://${host}:8443/`, // non-standard port
  `https://evil.example/?u=https://${host}/`, // allowed host only in the query
  `https://${host}@evil.example/`, // allowed host as the username
  "https://169.254.169.254/metadata/v1", // metadata service
  "https://localhost/",
  "file:///etc/passwd",
  "not a url",
  "",
];
