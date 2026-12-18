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
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scan  # noqa: E402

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
    {"id": "ctgm",  "name": "CTG Media",     "root": "https://media.ctgfun.com/disk3/"},
    {"id": "n48",   "name": "File Server",   "root": "http://146.196.48.10/FILE--SERVER/"},
]


def build_server(srv, depth, workers, cap_per_cat):
    cache = scan.Cache(os.path.join(CACHE, f"srv-{srv['id']}.json"))
    t0 = time.time()
    files, errors = scan.crawl(srv["root"], cache, workers, depth, None, verbose=False)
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
    args = ap.parse_args()

    os.makedirs(OUT, exist_ok=True)
    only = [x.strip() for x in args.only.split(",") if x.strip()]
    todo = [s for s in SERVERS if not only or s["id"] in only]

    index = []
    for srv in todo:
        print(f"== {srv['id']} {srv['root']}", flush=True)
        try:
            payload = build_server(srv, args.depth, args.workers, args.cap_per_cat)
        except Exception as e:  # noqa: BLE001
            print(f"   FAILED {type(e).__name__}: {e}", flush=True)
            continue
        if payload["count"] == 0:
            print("   empty, skipped", flush=True)
            continue
        with open(os.path.join(OUT, f"{srv['id']}.json"), "w", encoding="utf-8") as f:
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
