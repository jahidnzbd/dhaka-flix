# -*- coding: utf-8 -*-
"""
One playlist for OTT Navigator / IPTV players:

    live channels + DhakaFlix movies  (from kodi.m3u)
  + Circle FTP folders + CTG Movies   (docs/circle-folders.json, docs/ctg.json)
  + every extra BDIX movie server     (from docs/srv/*.json)

Writes docs/ott.m3u. Groups look like  "DhakaFlix 7 · English Movies",
so the OTT player shows one folder per server / shelf.

Every entry carries tvg-logo so OTT Navigator shows artwork in the movie list:
  * local mirrors in docs/thumbs  -> short name, prefixed by the header url-logo
  * the poster file on the movie server itself (http/https URL)
  * docs/poster_lookup.json -> IMDb posters resolved by poster_lookup.py
"""
from __future__ import annotations

import glob
import json
import os
import re
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "docs")
SRV = os.path.join(DOCS, "srv")
OUT = os.path.join(DOCS, "ott.m3u")
LOOKUP = os.path.join(DOCS, "poster_lookup.json")
THUMB_PREFIX = "https://jahidnzbd.github.io/dhaka-flix/thumbs/"

ORDER = ["flx7", "flx8", "flx10", "flx12", "ftp1", "ftp2", "ftp3", "ftp4", "ftp5",
         "ftp7", "disc1", "disc2", "amad", "ctgm", "n48"]

SEASONISH = re.compile(r"^(?:season|ssason|series|episode|^ep\b|special|part|disc|bonus)", re.I)


def norm(t):
    t = re.sub(r"^\s*\d{1,3}\s+", "", str(t or ""))
    return re.sub(r"[^a-z0-9]+", "", t.lower())


def lookup_key(title, year):
    return "%s|%s" % (norm(title), str(year or "").strip())


def thumb_short(rel):
    """'thumbs/p-123.jpg' -> 'p-123.jpg' (url-logo header supplies the prefix)."""
    if not rel:
        return ""
    rel = str(rel).strip()
    if rel.startswith("thumbs/"):
        return rel[len("thumbs/"):]
    return rel


def _load(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def load_lookup():
    d = _load(LOOKUP)
    items = d.get("items") if isinstance(d, dict) else None
    return items if isinstance(items, dict) else {}


def title_map():
    """norm(title) -> logo value: 'short.jpg' (local mirror) or full http(s) URL.

    Local mirrors (docs/thumbs, served from GitHub Pages) win over remote URLs.
    """
    local, remote = {}, {}

    def add(m, title, logo):
        k = norm(title)
        if k and logo and k not in m:
            m[k] = logo

    mv = _load(os.path.join(DOCS, "movies.json"))
    for r in mv.get("movies", []):
        th = next((x for x in r if isinstance(x, str) and x.startswith("thumbs/")), "")
        if th:
            add(local, r[0], thumb_short(th))
        p = r[10] if len(r) > 10 else ""
        if p:
            add(remote, r[0], p)

    cf = _load(os.path.join(DOCS, "circle-folders.json"))
    for f in cf.get("folders", []):
        for it in f.get("items", []):
            if len(it) > 5 and it[5]:
                add(local, it[0], thumb_short(it[5]))

    ct = _load(os.path.join(DOCS, "ctg.json"))
    for r in ct.get("items", []):
        if len(r) > 5 and r[5]:
            add(local, r[0], thumb_short(r[5]))

    ci = _load(os.path.join(DOCS, "circle-items.json"))
    for r in ci.get("items", []):
        th = next((x for x in r if isinstance(x, str) and x.startswith("thumbs/")), "")
        if th:
            add(local, r[0], thumb_short(th))

    pm = _load(os.path.join(DOCS, "posters.json"))
    for k, v in pm.items():
        add(local, k, thumb_short(v))

    out = dict(local)
    for k, v in remote.items():
        out.setdefault(k, v)
    return out


def _series_from_url(url):
    """'.../Under the Dome (TV Series 2013-2015) 720p/Season 3/file.mkv' -> folder above Season."""
    try:
        path = urllib.parse.unquote(str(url).split("?")[0])
    except Exception:  # noqa: BLE001
        return ""
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    for i in range(len(parts) - 1, 0, -1):
        if SEASONISH.match(parts[i].strip()):
            return parts[i - 1]
    return ""


def _split_year(name):
    m = re.search(r"\((\d{4})", str(name))
    yr = m.group(1) if m else ""
    t = re.split(r"\s+\(", str(name), 1)[0]
    t = re.sub(r"[\s._\-–]+$", "", t).strip()
    return t, yr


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
        except Exception:  # noqa: BLE001
            continue
        if d.get("movies") and (d.get("count") or 0) >= 20:
            out.append((ORDER.index(sid) if sid in ORDER else 99, sid, d))
    out.sort(key=lambda t: (t[0], t[1]))
    return out


def extinf(group, label, logo):
    if logo:
        return f'#EXTINF:-1 group-title="{group}" tvg-logo="{logo}",{label}'
    return f'#EXTINF:-1 group-title="{group}",{label}'


def build_lines():
    """Return (lines, missing) - missing maps lookup_key -> [title, year]."""
    lookup = load_lookup()
    tmap = title_map()
    missing = {}

    def logo_for(local, remote, title, year, url=""):
        if local:
            return thumb_short(local)
        if remote:
            return remote
        # kodi.m3u / IMDb Top-250 labels carry a sorting prefix: "144 Jurassic Park"
        title = re.sub(r"^\s*\d{1,3}\s+", "", str(title or "")).strip()
        year = str(year or "").strip()
        k = norm(title)
        if k:
            if k in tmap:
                return tmap[k]
            for key in (lookup_key(title, year), lookup_key(title, "")):
                if lookup.get(key):
                    return lookup[key]
        if SEASONISH.match(str(title or "").strip()):
            sname = _series_from_url(url)
            if sname:
                st, sy = _split_year(sname)
                k2 = norm(st)
                if k2 in tmap:
                    return tmap[k2]
                for key in (lookup_key(st, sy), lookup_key(st, "")):
                    if lookup.get(key):
                        return lookup[key]
                if k2:
                    missing.setdefault(lookup_key(st, sy), [st, sy])
            return ""
        if k:
            missing.setdefault(lookup_key(title, year), [title, year])
        return ""

    base, src = base_lines()
    base_out = []
    for x in base:
        if (x.startswith("#EXTINF") and 'tvg-logo="' not in x
                and 'group-title="9 Movie' in x):
            grp = x.split('group-title="', 1)[1].split('"', 1)[0]
            label = x.split(",", 1)[1] if "," in x else ""
            m = re.match(r"^\s*\d{1,3}\s+(.*?)\s*(?:\((\d{4})\))?\s*$", label)
            title = (m.group(1) if m else label).strip()
            year = (m.group(2) if m and m.group(2) else "")
            logo = logo_for("", "", title, year)
            if logo:
                x = x.replace(f'group-title="{grp}"', f'group-title="{grp}" tvg-logo="{logo}"')
        base_out.append(x)

    # Circle FTP and CTG Movies are separate catalogues, not part of kodi.m3u
    circ, ctg = [], []
    cf = _load(os.path.join(DOCS, "circle-folders.json"))
    for f in cf.get("folders", []):
        fname = f.get("name", "")
        for it in f.get("items", []):
            title, year, qual, folder, url = it[0], it[1], it[2], it[3], it[4]
            th = it[5] if len(it) > 5 else ""
            label = " ".join(x for x in (title, year, qual) if x)
            logo = logo_for(th, "", title, year, url)
            circ.append((f"Circle FTP · {fname or folder}", label, url, logo))

    ct = _load(os.path.join(DOCS, "ctg.json"))
    for it in ct.get("items", []):
        title, year, folder, url = it[0], it[1], it[3], it[4]
        th = it[5] if len(it) > 5 else ""
        label = " ".join(x for x in (title, year) if x)
        logo = logo_for(th, "", title, year, url)
        ctg.append((f"CTG · {folder or 'Movies'}", label, url, logo))

    lines = [f'#EXTM3U url-logo="{THUMB_PREFIX}"']
    lines.extend(base_out)
    base_n = sum(1 for x in base_out if x.startswith("#EXTINF"))

    for group, label, url, logo in circ + ctg:
        lines.append(extinf(group, label, logo))
        lines.append(url)

    added, per = 0, []
    for _, sid, d in server_files():
        name = d.get("name", sid)
        n = 0
        for m in d["movies"]:
            title, year, qual, cat, url = m[0], m[1], m[2], m[3], m[4]
            p = m[10] if len(m) > 10 else ""
            th = m[11] if len(m) > 11 else ""
            label = " ".join(x for x in (title, year, qual) if x)
            group = f"{name} · {cat}" if cat else name
            logo = logo_for(th, p, title, year, url)
            lines.append(extinf(group, label, logo))
            lines.append(url)
            n += 1
        added += n
        per.append((name, n))

    return lines, missing, dict(base_n=base_n, src=src, circ=len(circ), ctg=len(ctg),
                                added=added, per=per)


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

    lines, missing, info = build_lines()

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

    exts = [x for x in lines if x.startswith("#EXTINF")]
    with_logo = sum(1 for x in exts if 'tvg-logo="' in x)
    print(json.dumps({
        "file": "docs/ott.m3u",
        "base_from": info["src"], "base_entries": info["base_n"],
        "circle_entries": info["circ"], "ctg_entries": info["ctg"],
        "server_entries": info["added"],
        "total": info["base_n"] + info["circ"] + info["ctg"] + info["added"],
        "servers": info["per"], "dropped_groups": dropped,
        "logos": {"with": with_logo, "without": len(exts) - with_logo,
                  "lookup_todo": len(missing)},
        "kb": round(os.path.getsize(OUT) / 1024),
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
