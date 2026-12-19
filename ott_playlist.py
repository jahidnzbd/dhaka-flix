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
        if d.get("movies") and (d.get("count") or 0) >= 20:
            out.append((ORDER.index(sid) if sid in ORDER else 99, sid, d))
    out.sort(key=lambda t: (t[0], t[1]))
    return out


def circle_entries():
    """Circle FTP folders (docs/circle-folders.json) -> one group per folder."""
    p = os.path.join(DOCS, "circle-folders.json")
    if not os.path.exists(p):
        return []
    try:
        d = json.load(open(p, encoding="utf-8"))
    except Exception:
        return []
    out = []
    for f in d.get("folders", []):
        fname = f.get("name", "")
        for it in f.get("items", []):
            title, year, qual, folder, url = it[0], it[1], it[2], it[3], it[4]
            label = " ".join(x for x in (title, year, qual) if x)
            out.append((f"Circle FTP · {fname or folder}", label, url))
    return out


def ctg_entries():
    """CTG Movies (docs/ctg.json) -> one group per shelf."""
    p = os.path.join(DOCS, "ctg.json")
    if not os.path.exists(p):
        return []
    try:
        d = json.load(open(p, encoding="utf-8"))
    except Exception:
        return []
    out = []
    for it in d.get("items", []):
        title, year, folder, url = it[0], it[1], it[3], it[4]
        label = " ".join(x for x in (title, year) if x)
        out.append((f"CTG · {folder or 'Movies'}", label, url))
    return out


def group_counts(lines):
    out = {}
    for x in lines:
        if x.startswith("#EXTINF") and 'group-title="' in x:
            g = x.split('group-title="', 1)[1].split('"', 1)[0]
            out[g] = out.get(g, 0) + 1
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

    # Circle FTP and CTG Movies are separate catalogues, not part of kodi.m3u
    circ = circle_entries()
    ctg = ctg_entries()
    for group, label, url in circ + ctg:
        lines.append(f'#EXTINF:-1 group-title="{group}",{label}')
        lines.append(url)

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

    # a group that had real content and is suddenly gone is a broken upstream crawl
    old_counts = {}
    if os.path.exists(OUT):
        try:
            old_counts = group_counts(open(OUT, encoding="utf-8").read().splitlines())
        except Exception:  # noqa: BLE001
            old_counts = {}
    new_counts = group_counts(lines)
    dropped = sorted(g for g, n in old_counts.items()
                     if n >= 20 and new_counts.get(g, 0) < n * 0.2)

    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(json.dumps({
        "file": "docs/ott.m3u",
        "base_from": src, "base_entries": base_n,
        "circle_entries": len(circ), "ctg_entries": len(ctg),
        "server_entries": added, "total": base_n + len(circ) + len(ctg) + added,
        "servers": per, "dropped_groups": dropped,
        "kb": round(os.path.getsize(OUT) / 1024),
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
