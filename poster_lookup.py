# -*- coding: utf-8 -*-
"""
Resolve IMDb poster URLs for playlist titles that have no artwork of their own.

ott_playlist.py already knows three poster sources:
    local mirrors in docs/thumbs, the movie server's own poster file, and
    docs/movies.json (DhakaFlix 14).
Everything still without a logo is listed by ott_playlist.build_lines() as
`missing`. This script asks the public IMDb suggestion endpoint for each of
those titles and caches the answer in docs/poster_lookup.json:

    {"items": {"<norm title>|<year>": "https://m.media-amazon.com/....jpg"}}

Negative results are cached as "" so a title is only looked up once.

Run:  python poster_lookup.py [limit]
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.stdout.reconfigure(encoding="utf-8")

import ott_playlist as op

LOOKUP = op.LOOKUP
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"
SKIP_TYPES = {"video game", "music video", "podcast episode", "podcast series"}
WORKERS = 8
MIN_GAP = 0.10   # seconds between requests, globally (~5.5/s): IMDb answers 429 above that
LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 else 0

_pace_lock = threading.Lock()
_next_at = [0.0]


def _pace():
    with _pace_lock:
        now = time.time()
        if _next_at[0] > now:
            time.sleep(_next_at[0] - now)
        _next_at[0] = time.time() + MIN_GAP


def norm(t):
    return re.sub(r"[^a-z0-9]+", "", str(t or "").lower())


def small(url):
    """Use the ~300px variant so TV boxes do not pull 1-2 MB posters."""
    if "._V1_" in url:
        return url.split("._V1_")[0] + "._V1_SX300.jpg"
    return url


def api(query):
    _pace()
    u = ("https://v3.sg.media-imdb.com/suggestion/x/%s.json?includeVideos=0"
         % urllib.parse.quote(query.lower()))
    req = urllib.request.Request(u, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def pick(title, year, items):
    nt = norm(title)
    if not nt:
        return ""
    best, best_score = "", 0
    for it in items or []:
        if not str(it.get("id", "")).startswith("tt"):
            continue
        if str(it.get("q", "")).lower() in SKIP_TYPES:
            continue
        img = (it.get("i") or {}).get("imageUrl") or ""
        if not img:
            continue
        nl = norm(it.get("l", ""))
        if nl == nt:
            name = 100
        elif nl.startswith(nt) or nt.startswith(nl):
            name = 60
        else:
            continue
        y = it.get("y")
        ys = 0
        yi = None
        try:
            yi = int(str(year)[:4]) if year else None
        except Exception:  # noqa: BLE001
            yi = None
        if yi:
            if y == yi:
                ys = 40
            elif y and abs(y - yi) <= 1:
                ys = 25
        else:
            ys = 20 if y else 0
        score = name + ys
        # a series/movie with an exact name beats a short or a game
        if str(it.get("q", "")).lower() in ("feature", "tv series", "tv mini-series", "tv movie"):
            score += 5
        if score > best_score:
            best, best_score = img, score
    return small(best) if best_score >= 100 else ""


def lookup_one(title, year):
    """Try 'title year', then 'title' alone.

    Returns (poster_url, ok). ok is False when every attempt failed on the
    network, so a transient error is never cached as 'no poster'.
    """
    tries = []
    if year:
        tries.append(("%s %s" % (title, year), year))
        tries.append((title, year))
    else:
        tries.append((title, ""))
    answered = False
    for q, y in tries:
        d = None
        for attempt in range(4):
            try:
                d = api(q)
                break
            except Exception as e:  # noqa: BLE001
                if "429" in str(e):
                    time.sleep(2.5 + attempt * 1.5)
                else:
                    time.sleep(0.8 * (attempt + 1))
        if d is None:
            continue
        answered = True
        got = pick(title, y, d.get("d") or [])
        if got:
            return got, True
    return "", answered


def main():
    lines, missing, _info = op.build_lines()
    existing = op.load_lookup()
    todo = [(k, v[0], v[1]) for k, v in missing.items() if k not in existing]
    if LIMIT:
        todo = todo[:LIMIT]
    print("titles without artwork: %d · cached: %d · to look up: %d"
          % (len(missing), len(missing) - len([1 for k in missing if k not in existing]),
             len(todo)), flush=True)
    if not todo:
        return 0

    out = dict(existing)
    lock = threading.Lock()
    done = 0
    hits = 0
    failed = 0
    t0 = time.time()

    def work(k, title, year):
        return k, lookup_one(title, year)

    # save in batches while looking up, so an interrupted run keeps its work
    payload = {"generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"), "items": out}

    def save():
        payload["generatedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        payload["items"] = out
        tmp = LOOKUP + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
            f.write("\n")
        os.replace(tmp, LOOKUP)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futs = [pool.submit(work, k, t, y) for k, t, y in todo]
        for fut in as_completed(futs):
            k, (url, ok) = fut.result()
            with lock:
                done += 1
                if ok:
                    out[k] = url or ""
                    if url:
                        hits += 1
                else:
                    failed += 1
                if done % 100 == 0 or done == len(todo):
                    save()
                    print("  %d/%d  found %d  failed %d  (%.0fs)"
                          % (done, len(todo), hits, failed, time.time() - t0), flush=True)
    save()
    print("wrote poster_lookup.json: %d keys (%d with poster, %d network failures not cached)"
          % (len(out), sum(1 for v in out.values() if v), failed), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
