# -*- coding: utf-8 -*-
"""
One playlist for OTT Navigator / IPTV players:

    live channels + DhakaFlix movies  (from kodi.m3u)
  + every extra BDIX movie server     (from docs/srv/*.json)

Writes docs/ott.m3u. Groups look like  "DhakaFlix 7 · English Movies",
so the OTT player's Media library shows one folder per server.
"""
from __future__ import annotations

import glob
import json
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "docs")
SRV = os.path.join(DOCS, "srv")
OUT = os.path.join(DOCS, "ott.m3u")

ORDER = ["flx7", "flx8", "flx10", "flx12", "ftp1", "ftp2", "ftp3", "ftp4", "ftp5",
         "ftp7", "disc1", "disc2", "amad", "ctgm", "n48"]


def base_lines():
    """Live list + the main DhakaFlix movies, already health-checked by playlists.py."""
    for name in ("kodi.m3u", "lists.m3u"):
        p = os.path.join(DOCS, name)
        if not os.path.exists(p):
            continue
        lines = [x for x in open(p, encoding="utf-8").read().splitlines() if x.strip()]
        lines = [x for x in lines if x != "#EXTM3U"]
        if lines:
            return lines, name
    return [], ""


def server_files():
    files = [p for p in glob.glob(os.path.join(SRV, "*.json"))
             if os.path.basename(p) != "index.json"]
    out = []
    for p in files:
        sid = os.path.basename(p)[:-5]
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        if d.get("movies"):
            out.append((ORDER.index(sid) if sid in ORDER else 99, sid, d))
    out.sort(key=lambda t: (t[0], t[1]))
    return out


def main():
    for s in (__import__("sys").stdout, __import__("sys").stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass

    base, src = base_lines()
    lines = ["#EXTM3U"]
    lines.extend(base)
    base_n = sum(1 for x in base if x.startswith("#EXTINF"))

    added, per = 0, []
    for _, sid, d in server_files():
        name = d.get("name", sid)
        n = 0
        for m in d["movies"]:
            title, year, qual, cat, url = m[0], m[1], m[2], m[3], m[4]
            label = " ".join(x for x in (title, year, qual) if x)
            group = f"{name} · {cat}" if cat else name
            lines.append(f'#EXTINF:-1 group-title="{group}",{label}')
            lines.append(url)
            n += 1
        added += n
        per.append((name, n))

    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(json.dumps({
        "file": "docs/ott.m3u",
        "base_from": src, "base_entries": base_n,
        "server_entries": added, "total": base_n + added,
        "servers": per, "kb": round(os.path.getsize(OUT) / 1024),
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
