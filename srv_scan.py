# -*- coding: utf-8 -*-
"""
Multi-server catalogue builder for DhakaFlix TV.

Reuses scan.py's h5ai parser/crawler, but writes one small payload per server
so the TV app can load only the tab you open:

    docs/srv/<id>.json   {name, root, count, categories[], movies[]}
    docs/srv/<id>.m3u

Usage:
    python srv_scan.py --only flx7
    python srv_scan.py            # every server below
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from html import unescape
import urllib.parse
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan  # noqa: E402

# ---------------------------------------------------------------- listings
# scan.parse_rows only knows h5ai's fallback table.  Some BDIX boxes are plain
# Apache autoindex ("Index of /"), which is a different table shape: those came
# back as "0 titles" and looked empty even though the folders were right there.
_TR = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_A = re.compile(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.S | re.I)
_TD = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_ORIG_PARSE = scan.parse_rows


_PRE_A = re.compile(r'<a href="([^"]+)">([^<]*)</a>([^<]*)', re.I)
_MON = {m: k for k, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}

def parse_any(html):
    rows = _ORIG_PARSE(html)
    if rows:
        return rows
    out = []
    for tr in _TR.findall(html):
        m = _A.search(tr)
        if not m:
            continue
        href = m.group(1).strip()
        name = unescape(_TAG.sub("", m.group(2)).strip())
        if (not href or href.startswith(("?", "#", "javascript:", "mailto:"))
                or "://" in href or href in ("../", "/")
                or name.lower() in ("parent directory", "..", ".")):
            continue
        date = size = ""
        for cell in (_TAG.sub("", c).strip() for c in _TD.findall(tr)):
            if re.match(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}", cell):
                date = cell[:16]
            elif re.match(r"^[\d.,]+\s*[KMGT]?i?B$", cell, re.I):
                size = cell
        out.append({"href": href, "name": name, "date": date, "size": size})
    if out:
        return out
    # classic Apache "Index of /" - names live inside <pre>, one <a> per line
    for href, txt, tail in _PRE_A.findall(html):
        href = href.strip()
        if (not href or href.startswith(("?", "#", "javascript:", "mailto:"))
                or "://" in href or href in ("../", "/")):
            continue
        raw = urllib.parse.unquote(href.rstrip("/").split("/")[-1])
        name = unescape(raw or _TAG.sub("", txt).strip())
        if not name or name in (".", ".."):
            continue
        date = size = ""
        m = re.search(r"(\d{2})-([A-Za-z]{3})-(\d{4})\s+(\d{2}:\d{2})", tail)
        if m and m.group(2) in _MON:
            date = "%s-%02d-%s %s" % (m.group(3), _MON[m.group(2)], m.group(1), m.group(4))
        ms = re.search(r"(\d+(?:\.\d+)?\s*[KMGT])\s*$", tail.strip())
        if ms:
            size = ms.group(1) + "B"
        out.append({"href": href, "name": name, "date": date, "size": size})
    return out


scan.parse_rows = parse_any

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "docs", "srv")
CACHE = os.path.join(HERE, ".cache")

# id -> label shown on the TV + h5ai root
SERVERS = [
    {"id": "flx7",  "name": "DhakaFlix 7",   "root": "http://172.16.50.7/DHAKA-FLIX-7/"},
    {"id": "flx8",  "name": "DhakaFlix 8",   "root": "http://172.16.50.8/DHAKA-FLIX-8/"},
    {"id": "flx10", "name": "DhakaFlix 10",  "root": "http://172.16.50.10/DHAKA-FLIX-10/"},
    {"id": "flx12", "name": "DhakaFlix 12",  "root": "http://172.16.50.12/DHAKA-FLIX-12/"},
    {"id": "ftp1",  "name": "FTPBD 1",       "root": "https://server1.ftpbd.net/FTP-1/"},
    {"id": "ftp2",  "name": "FTPBD 2",       "root": "https://server2.ftpbd.net/FTP-2/"},
    {"id": "ftp3",  "name": "FTPBD 3",       "root": "https://server3.ftpbd.net/FTP-3/"},
    {"id": "ftp4",  "name": "FTPBD 4",       "root": "https://server4.ftpbd.net/FTP-4/"},
    {"id": "ftp5",  "name": "FTPBD 5",       "root": "https://server5.ftpbd.net/FTP-5/"},
    {"id": "ftp7",  "name": "FTPBD 7",       "root": "https://server7.ftpbd.net/FTP-7/"},
    {"id": "disc1", "name": "Discovery 1",   "root": "http://cdn1.discoveryftp.net/"},
    {"id": "disc2", "name": "Discovery 2",   "root": "http://cdn2.discoveryftp.net/"},
    {"id": "amad",  "name": "Amader FTP",    "root": "http://amaderftp.net/"},
    {"id": "ctgm",  "name": "CTG Media",     "root": "https://media.ctgfun.com/"},
    {"id": "n48",   "name": "File Server",   "root": "http://146.196.48.10/FILE--SERVER/"},
]


def crawl_generic(root, cache, workers, max_depth):
    """Same record shape as scan.crawl, but relative links resolve correctly."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from urllib.parse import urljoin

    root = root if root.endswith("/") else root + "/"
    files, errors, seen = [], [], set()
    level = [(root, 0, "")]

    def read(url):
        rows = cache.get(url)
        if rows is None:
            rows = parse_any(scan.fetch(url))
            cache.put(url, rows, str(len(rows)))
        return rows

    while level:
        nxt = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {}
            for url, depth, trail in level:
                if url in seen:
                    continue
                seen.add(url)
                futs[pool.submit(read, url)] = (url, depth, trail)
            for fut in as_completed(futs):
                url, depth, trail = futs[fut]
                try:
                    rows = fut.result()
                except Exception as e:  # noqa: BLE001
                    errors.append(str(e))
                    continue
                for row in rows:
                    href, name = row["href"], row["name"]
                    child = urljoin(url, href)
                    child_trail = f"{trail}/{name}" if trail else name
                    if href.endswith("/"):
                        if name.lower() in scan.SKIP_DIR:
                            continue
                        if depth + 1 <= max_depth:
                            nxt.append((child, depth + 1, child_trail))
                        continue
                    ext = os.path.splitext(name)[1].lower()
                    if ext in scan.IMAGE_EXT and scan.is_poster_name(name):
                        kind = "image"
                    elif ext in scan.MEDIA_EXT:
                        kind = "video"
                    else:
                        continue
                    files.append({
                        "name": name, "url": child, "path": child_trail,
                        "depth": depth, "date": row.get("date", ""),
                        "sizeText": row.get("size", ""),
                        "size": scan.parse_size(row.get("size", "")),
                        "ext": ext.lstrip("."), "kind": kind,
                    })
        level = sorted(set(nxt))
    return files, errors


def build_server(srv, depth, workers, cap_per_cat, fresh=False):
    if fresh:
        # a throw-away cache: re-reading a listing the old parser already stored
        # as "empty" would keep the server looking empty for ever
        import tempfile
        cache = scan.Cache(os.path.join(
            tempfile.gettempdir(), f"srv-{srv['id']}-{int(time.time())}.json"))
    else:
        cache = scan.Cache(os.path.join(CACHE, f"srv-{srv['id']}.json"))
    t0 = time.time()
    files, errors = crawl_generic(srv["root"], cache, workers, depth)
    movies = scan.build(files, srv["root"])
    cache.save()

    cats = {}
    for m in movies:
        cats.setdefault(m["category"], []).append(m)
    keep = []
    for cat, items in cats.items():
        items.sort(key=lambda m: (-m["ts"], m["title"].lower()))
        keep.extend(items[:cap_per_cat] if cap_per_cat else items)
    keep.sort(key=lambda m: (-m["ts"], m["title"].lower()))

    compact = [[m["title"], m["year"], m["quality"], m["category"], m["url"],
                m["sizeText"], m["date"], m["ts"], m.get("versions", 1), m["ext"],
                m.get("poster", ""), m.get("thumb", "")] for m in keep]
    counts = {}
    for m in keep:
        counts[m["category"]] = counts.get(m["category"], 0) + 1
    return {
        "id": srv["id"], "name": srv["name"], "root": srv["root"],
        "count": len(compact),
        "found": len(movies),
        "categories": [{"name": k, "count": v} for k, v in
                       sorted(counts.items(), key=lambda kv: -kv[1])],
        "movies": compact,
        "errors": len(errors),
        "seconds": round(time.time() - t0, 1),
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def write_m3u(payload, path):
    lines = ["#EXTM3U"]
    for t, y, q, c, u, sz, d, ts, v, e, p, th in payload["movies"]:
        label = " ".join(x for x in (t, y, q) if x)
        lines.append(f'#EXTINF:-1 group-title="{c}",{label}')
        lines.append(u)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass

    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--depth", type=int, default=5)
    ap.add_argument("--workers", type=int, default=24)
    ap.add_argument("--cap-per-cat", type=int, default=400,
                    help="keep the newest N titles per category (0 = everything)")
    ap.add_argument("--fresh", action="store_true",
                    help="ignore the saved listings cache (use after a parser fix)")
    args = ap.parse_args()

    os.makedirs(OUT, exist_ok=True)
    only = [x.strip() for x in args.only.split(",") if x.strip()]
    todo = [s for s in SERVERS if not only or s["id"] in only]

    index = []
    for srv in todo:
        print(f"== {srv['id']} {srv['root']}", flush=True)
        try:
            payload = build_server(srv, args.depth, args.workers, args.cap_per_cat, args.fresh)
        except Exception as e:  # noqa: BLE001
            print(f"   FAILED {type(e).__name__}: {e}", flush=True)
            continue
        if payload["count"] == 0:
            print("   empty, skipped", flush=True)
            continue
        dest = os.path.join(OUT, f"{srv['id']}.json")
        # a half-reachable server must not replace a good catalogue with a stub
        try:
            prev = json.load(open(dest, encoding="utf-8")).get("count") or 0
        except Exception:  # noqa: BLE001
            prev = 0
        if prev >= 20 and payload["count"] < prev * 0.5:
            print(f"   kept previous {srv['id']}.json ({prev} titles; this run got "
                  f"{payload['count']}) - crawl incomplete", flush=True)
            continue
        with open(dest, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        write_m3u(payload, os.path.join(OUT, f"{srv['id']}.m3u"))
        index.append({"id": srv["id"], "name": srv["name"], "count": payload["count"],
                      "categories": [c["name"] for c in payload["categories"]]})
        print(f"   {payload['count']} titles (found {payload['found']}) in {payload['seconds']}s"
              f"  cats={[c['name'] for c in payload['categories']][:6]}", flush=True)

    if not only:
        with open(os.path.join(OUT, "index.json"), "w", encoding="utf-8") as f:
            json.dump({"generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"), "servers": index},
                      f, ensure_ascii=False, indent=1)
        print(f"index: {len(index)} servers")


if __name__ == "__main__":
    main()
