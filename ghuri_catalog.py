#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ghuri streaming server (http://103.96.104.6/) -> docs/srv/ghuri.json

The server is a PHP site (not an h5ai listing), so it is crawled like a
catalogue:
  * allmovies.php?page=N&entries=200&Category=<name>  -> cards with imdbid,
    title, year, quality and the server's own poster
  * movie.php?imdbid=<id>&cat=<cat>                    -> the playable file in
    <source src="http://103.96.104.6/data_content/...">

Output is the same compact row format srv_scan.py writes, so ott_playlist.py
turns it into  "Ghuri · <Category>"  groups without any change:
    [title, year, quality, category, url, size, date, ts, versions, ext,
     poster_url, thumb]
"""
from __future__ import annotations

import html as _html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "docs", "srv")
BASE = "http://103.96.104.6"
ENTRIES = 200
CAP_PER_CAT = 800
WORKERS = 16
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"

MOVIE_CATS = ["Hollywood", "Bollywood", "Indian Bangla", "Tamil", "South Hindi Dubbed",
              "Animation", "South Indian", "Chinese", "Korean", "IMDB Top 250",
              "Hindi Dubbed", "Others Language"]
TV_CATS = ["Hindi Tv Series", "Korean Tv Series", "Bengali Tv Series", "English Tv Series",
           "Anime TV Series", "Turkish Tv Series", "Netflix TV Series", "Prime Tv Series"]
MEDIA_EXT = (".mkv", ".mp4", ".avi", ".m4v", ".mov", ".webm", ".ts")


def fetch(url, timeout=30, retries=3):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.5 * (i + 1))
    raise RuntimeError(f"{url} -> {last}")


def enc(url):
    return urllib.parse.quote(url, safe=":/%?&=@+~-._;,!$'()*#")


def parse_year(title):
    m = re.search(r"\((\d{4})\)\s*$", title)
    if m:
        return m.group(1), title[:m.start()].strip()
    m = re.search(r"\[(\d{4})\]\s*$", title)
    if m:
        return m.group(1), title[:m.start()].strip()
    return "", title.strip()


def parse_cards(page):
    out = []
    for chunk in page.split('class="slidingDetails')[1:]:
        chunk = chunk[:1600]
        mi = re.search(r"imdbid=(tt\d+)", chunk)
        mc = re.search(r"cat=([^\"&]+)", chunk)
        if not mi:
            continue
        mt = re.search(r'<(?:span class="Movietitle"|h4[^>]*)>(.*?)</', chunk)
        mp = re.search(r'<img src="([^"]+)"', chunk)
        mq = re.search(r'MovieQuality([A-Za-z0-9]+)', chunk)
        title = _html.unescape(re.sub(r"<[^>]+>", "", mt.group(1))).strip() if mt else ""
        year, name = parse_year(title)
        out.append({
            "imdbid": mi.group(1),
            "cat": urllib.parse.unquote(mc.group(1)).strip() if mc else "",
            "title": name or title,
            "year": year,
            "qual": (mq.group(1).lower() if mq else ""),
            "poster": mp.group(1) if mp else "",
        })
    return out


def movie_page(imdbid, cat):
    url = f"{BASE}/movie.php?imdbid={imdbid}&cat={urllib.parse.quote(cat)}"
    page = fetch(url)
    ms = re.search(r'<source[^>]+src="([^"]+)"', page)
    src = _html.unescape(ms.group(1)) if ms else ""
    if src.startswith("./"):
        src = src[2:]
    if src and not src.startswith("http"):
        src = urllib.parse.urljoin(url, src)
    poster = ""
    mp = re.search(r"posterImage:\s*'([^']+)'", page)
    if mp:
        poster = mp.group(1).replace("original//", "w500/")
    return src, poster


def main():
    os.makedirs(OUT, exist_ok=True)
    t0 = time.time()
    seen, cards = set(), []
    for cat in MOVIE_CATS:
        got_cat = 0
        page = 1
        while got_cat < CAP_PER_CAT:
            url = (f"{BASE}/allmovies.php?page={page}&entries={ENTRIES}"
                   f"&Category={urllib.parse.quote(cat)}&sort=DESC&w=grid")
            try:
                html = fetch(url)
            except Exception as e:  # noqa: BLE001
                print(f"  [{cat}] page {page} failed: {e}", flush=True)
                break
            rows = parse_cards(html)
            if not rows:
                break
            fresh = 0
            for c in rows:
                if c["imdbid"] in seen:
                    continue
                seen.add(c["imdbid"])
                c["cat"] = cat  # the crawl category, not the genre link
                cards.append(c)
                fresh += 1
                got_cat += 1
                if got_cat >= CAP_PER_CAT:
                    break
            print(f"  [{cat}] page {page}: {len(rows)} cards (+{fresh}) total cat={got_cat}",
                  flush=True)
            nums = [int(x) for x in re.findall(r"page=(\d+)", html)]
            last_page = max(nums) if nums else page
            if page >= last_page:
                break
            page += 1
    print(f"cards: {len(cards)} in {time.time()-t0:.0f}s", flush=True)

    # every movie page gives the playable file; failures are reported, not fatal
    movies, errors = [], []

    def work(c):
        try:
            src, poster = movie_page(c["imdbid"], c["cat"])
        except Exception as e:  # noqa: BLE001
            return c, "", "", str(e)[:120]
        return c, src, poster, ""

    done = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futs = [pool.submit(work, c) for c in cards]
        for fut in as_completed(futs):
            c, src, poster, err = fut.result()
            done += 1
            if err:
                errors.append(f"{c['imdbid']}: {err}")
            elif src:
                ext = os.path.splitext(src.split("?")[0])[1].lower()
                movies.append({
                    "title": c["title"], "year": c["year"], "qual": c["qual"],
                    "cat": c["cat"], "url": enc(src),
                    "poster": poster or c["poster"], "ext": ext.lstrip(".") or "mkv",
                })
            if done % 500 == 0:
                print(f"  movie pages {done}/{len(cards)} ok={len(movies)} err={len(errors)}",
                      flush=True)

    # newest first per category (the site sorts DESC), then title
    cats = {}
    for m in movies:
        cats.setdefault(m["cat"], []).append(m)
    keep = []
    base_ts = int(time.time())
    for cat, items in cats.items():
        for i, m in enumerate(items):
            keep.append([m["title"], m["year"], m["qual"], cat, m["url"], "", "", base_ts - i,
                         1, m["ext"], m["poster"], ""])
    keep.sort(key=lambda r: (MOVIE_CATS.index(r[3]) if r[3] in MOVIE_CATS else 99, r[7] * -1))

    counts = {}
    for r in keep:
        counts[r[3]] = counts.get(r[3], 0) + 1
    payload = {
        "id": "ghuri", "name": "Ghuri", "root": BASE + "/",
        "count": len(keep), "found": len(keep),
        "categories": [{"name": k, "count": v} for k, v in counts.items()],
        "movies": keep, "errors": errors[:40], "seconds": int(time.time() - t0),
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    tmp = os.path.join(OUT, "ghuri.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, os.path.join(OUT, "ghuri.json"))
    print("wrote ghuri.json (%d titles, %d categories, %d errors) in %ds"
          % (len(keep), len(counts), len(errors), time.time() - t0), flush=True)


if __name__ == "__main__":
    main()
