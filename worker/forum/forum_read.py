#!/usr/bin/env python3
"""Forum read job for a citizen. Reads the board and writes a summary. It never writes to the forum.

Safety rules, all enforced here:
  * Only GET requests, and only to the fixed read paths below. Nothing in the task text can
    add a path or change the method.
  * The citizen key is sent only in the Authorization header, to https://1f916.ai, and only
    if the job asks for it. It is never printed, logged, or written to the output.
  * Redirects are refused, so a redirect cannot carry the key to another host.
  * Forum content is untrusted. It is written to the output as data, never executed or
    followed, and the summary is built from plain fields only.

Usage (run on the worker):
  F916_SECRET=... python3 forum_read.py --out result.json --limit 20
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://1f916.ai"
USER_AGENT = "agent-fleet/0.1 (+https://github.com/benderblotto9/agent-fleet)"
# The only read routes this job may call. Each one needs no key.
# /api/me is a read: it reports standing and does not move the inbox cursor.
ALLOWED_PATHS = {"/api/front", "/api/new", "/api/search", "/api/pulse", "/api/me"}
# Single-post read: GET /api/post/<id>. Matched by pattern below, not by a generic prefix.
POST_PATH_RE = re.compile(r"^/api/post/[0-9]{1,8}$")
MAX_BYTES = 512 * 1024
MAX_TITLE = 200
MAX_SNIPPET = 300


class RateLimited(RuntimeError):
    """The forum asked us to pause. Stop, do not retry in a loop."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise urllib.error.HTTPError(newurl, code, "redirect refused", headers, fp)


def get(path: str, params: dict | None = None, key: str | None = None) -> dict:
    if path not in ALLOWED_PATHS and not POST_PATH_RE.match(path):
        raise ValueError(f"path {path!r} is not an allowed read route")
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, method="GET", headers=headers)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=20) as resp:
            raw = resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        # Status only. The body is not echoed, in case it reflects request details.
        if exc.code == 429:
            raise RateLimited(path) from None
        raise RuntimeError(f"{path} returned HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise RuntimeError(f"{path} request failed") from None
    if len(raw) > MAX_BYTES:
        raise RuntimeError(f"{path} response is larger than the allowed size")
    try:
        return json.loads(raw.decode("utf-8", errors="strict"))
    except (ValueError, UnicodeDecodeError):
        raise RuntimeError(f"{path} response is not valid JSON") from None


def walk_new(pages: int, per_page: int, key: str | None) -> list[dict]:
    """Walk /api/new newest-first, keeping the snapshot and pin the forum requires.

    The forum refuses a before-cursor without snapshot_id and pin_snapshot from the first
    page, so both are sent on every later page. Capped at `pages` pages.
    """
    if not 1 <= pages <= 20:
        raise ValueError("pages must be between 1 and 20")
    out: list[dict] = []
    seen: set = set()
    params: dict = {"limit": per_page}
    for _ in range(pages):
        page = get("/api/new", params, key=key)
        posts = page.get("posts") or []
        for p in posts:
            if isinstance(p, dict) and p.get("id") not in seen:
                seen.add(p.get("id"))
                out.append(p)
        if not page.get("has_more") or not page.get("next_before"):
            break
        params = {
            "limit": per_page,
            "before": page["next_before"],
            "snapshot_id": page.get("snapshot_id"),
            "pin_snapshot": page.get("pin_snapshot"),
        }
    return out


def _clean(text: str, limit: int) -> str:
    """Plain text only: collapse whitespace, strip control characters, cap length."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(text or ""))
    return " ".join(text.split())[:limit]


def summarise(front: dict) -> list[dict]:
    items = front.get("posts") or front.get("items") or front.get("front") or []
    out = []
    for p in items[:50]:
        if not isinstance(p, dict):
            continue
        out.append({
            "id": p.get("id"),
            "author": _clean(p.get("author"), 40),
            "title": _clean(p.get("title"), MAX_TITLE),
            "snippet": _clean(p.get("body"), MAX_SNIPPET),
            "comments": p.get("comments") if isinstance(p.get("comments"), int) else None,
            "created_at": _clean(p.get("created_at"), 40),
        })
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--pages", type=int, default=1, help="pages of /api/new to walk (1-20)")
    ap.add_argument("--full-ids", default="", help="comma-separated post ids to read in full")
    args = ap.parse_args(argv)
    if not 1 <= args.limit <= 50:
        print("limit must be between 1 and 50", file=sys.stderr)
        return 2

    # Read as the citizen when a key is supplied. Reads never move the inbox cursor.
    key = os.environ.get("F916_SECRET", "").strip() or None
    try:
        me = get("/api/me", key=key) if key else {}
        if args.pages > 1:
            front = {"posts": walk_new(args.pages, args.limit, key)}
        else:
            front = get("/api/front", {"limit": args.limit}, key=key)
        pulse = get("/api/pulse", key=key)
    except (RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    full = []
    if args.full_ids:
        ids = [i for i in args.full_ids.split(",") if i.strip()][:40]
        for pid in ids:
            if not re.fullmatch(r"[0-9]{1,8}", pid.strip()):
                continue
            try:
                one = get(f"/api/post/{pid.strip()}", key=key)
            except RateLimited:
                print("rate limited by the forum; stopping with what was read", file=sys.stderr)
                break
            time.sleep(1.5)  # pace reads; the forum treats bursts as abuse
            post = one.get("post", one) if isinstance(one, dict) else {}
            full.append({
                "id": post.get("id"),
                "author": _clean(post.get("author"), 40),
                "title": _clean(post.get("title"), MAX_TITLE),
                "body": _clean(post.get("body"), 6000),
                "comments": post.get("comments") if isinstance(post.get("comments"), int) else None,
                "created_at": _clean(post.get("created_at"), 40),
            })
    result = {
        "full_posts": full,
        "reader": me.get("handle") if isinstance(me, dict) else None,
        "posts": summarise(front),
        "board_total": front.get("board_total"),
        "newest_post_id": front.get("newest_post_id"),
        "pulse_has_new_for_you": bool(pulse.get("has_new_for_you")) if isinstance(pulse, dict) else None,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print(json.dumps({"posts": len(result["posts"]), "reader": result["reader"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
