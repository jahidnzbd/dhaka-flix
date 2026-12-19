#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Circle FTP - per-folder video catalogue for the Dhaka Flix TV app.

circle.py only publishes the folder shortcut list (36 top folders). This script
walks each folder one level into its year sub-folders and collects the actual
video files, so the TV app can show every folder as its own category row -
exactly like the DhakaFlix server rows - and play a title straight from the
file URL.

    folder/            Hindi Movies
      year/            2024, 2025, 2026 ...   (newest by mtime win)
        movie/         "Adbhut (2024) 1080p WEB-DL Hindi x264"
          movie.mkv

Posters are reused when the same title already has one from the API catalogue
(circle-items.json) or from the DhakaFlix server crawl (movies.json).

Run:  python circle_folders.py [per_folder_cap] [years]
"""
import concurrent.futures
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

sys.stdout.reconfigure(encoding="utf-8")

UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "docs")
CACHE = os.path.join(HERE, ".cache_circle")
CACHE_TTL = 6 * 3600

CAP = int(sys.argv[1]) if len(sys.argv) > 1 else 140
YEARS = int(sys.argv[2]) if len(sys.argv) > 2 else 3
WORKERS = 6

VIDEO_EXT = (".mkv", ".mp4", ".avi", ".m2ts", ".ts", ".mov", ".wmv", ".flv", ".webm", ".mpg", ".mpeg")
SKIP_EXT = (".srt", ".sub", ".idx", ".nfo", ".jpg", ".png", ".txt", ".url", ".sfv", ".rar", ".zip")

ROW = re.compile(r"<tr>(.*?)</tr>", re.S | re.I)
A = re.compile(r'<a href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
CELLS = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
TAG = re.compile(r"<[^>]+>")
YEAR_RE = re.compile(r"\((19|20)\d{2}\)")


def cache_path(url):
    return os.path.join(CACHE, hashlib.sha1(url.encode("utf-8")).hexdigest() + ".html")


def fetch(url, timeout=30, tries=2):
    cp = cache_path(url)
    if os.path.exists(cp) and time.time() - os.path.getmtime(cp) < CACHE_TTL:
        try:
            with open(cp, encoding="utf-8") as f:
                return f.read()
        except OSError:
            pass
    last = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                h = r.read().decode("utf-8", "replace")
            try:
                with open(cp, "w", encoding="utf-8") as f:
                    f.write(h)
            except OSError:
                pass
            return h
        except Exception as e:            # network hiccup on one folder must not stop the run
            last = e
            time.sleep(0.6)
    raise last


def listing(url):
    """h5ai fallback table -> [{href,name,dir,date,size}]"""
    h = fetch(url)
    out = []
    for row in ROW.findall(h):
        if "<td" not in row:
            continue
        cells = CELLS.findall(row)
        if len(cells) < 3:
            continue
        m = A.search(cells[1])
        if not m:
            continue
        href = m.group(1)
        name = TAG.sub("", m.group(2)).strip()
        if not name or name == "Parent Directory" or href.startswith("..") or href.startswith("?"):
            continue
        isdir = 'alt="folder"' in row
        date = TAG.sub("", cells[2]).strip()
        size = TAG.sub("", cells[3]).strip() if len(cells) > 3 else ""
        out.append({"href": urllib.parse.urljoin(url, href), "name": name,
                    "dir": isdir, "date": date, "size": size})
    return out


def epoch(date):
    try:
        # the server renders local Dhaka time
        return int(datetime.strptime(date, "%Y-%m-%d %H:%M")
                   .replace(tzinfo=timezone.utc).timestamp()) - 6 * 3600
    except Exception:
        return 0


def kb(size):
    m = re.match(r"([\d.]+)\s*(KB|MB|GB)", size or "", re.I)
    if not m:
        return 0
    n = float(m.group(1))
    u = m.group(2).upper()
    return int(n * {"KB": 1, "MB": 1024, "GB": 1024 * 1024}[u])


def split_name(name):
    """'Adbhut (2024) 1080p WEB-DL Hindi x264' -> ('Adbhut', '2024', '1080p WEB-DL Hindi x264')"""
    ys = list(YEAR_RE.finditer(name))
    if ys:
        y = ys[-1]
        title = name[:y.start()].strip()
        rest = name[y.end():].strip()
        return re.sub(r"\s{2,}", " ", title).strip(" -_."), name[y.start() + 1:y.start() + 5], rest
    m = re.search(r"\b(19|20)\d{2}\b", name)
    if m:
        return name[:m.start()].strip(" -_."), m.group(0), name[m.end():].strip()
    return name.strip(), "", ""


def poster_map():
    """title (lower, alnum) -> relative thumb path, from every known catalogue."""
    out = {}
    # artwork harvested by circle_posters.py (post API -> mirrored jpg)
    extra = os.path.join(OUT, "posters.json")
    if os.path.exists(extra):
        try:
            out.update(json.load(open(extra, encoding="utf-8")))
        except Exception:
            pass
    for fn in ("circle-items.json", "movies.json"):
        p = os.path.join(OUT, fn)
        if not os.path.exists(p):
            continue
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        for rows in ([d[k] for k in ("items", "movies") if isinstance(d.get(k), list)]
                     if isinstance(d, dict) else [d]):
            for r in rows:
                if not isinstance(r, list) or not r:
                    continue
                th = next((x for x in r if isinstance(x, str) and x.startswith("thumbs/")), "")
                if not th:
                    continue
                k = re.sub(r"[^a-z0-9]+", "", str(r[0]).lower())
                if k and k not in out:
                    out[k] = th
    return out


def norm(t):
    return re.sub(r"[^a-z0-9]+", "", str(t).lower())


YEAR_DIR = re.compile(r"^(19|20)\d{2}$")


def videos_in(inner):
    vids = [x for x in inner if not x["dir"] and x["name"].lower().endswith(VIDEO_EXT)
            and not x["name"].lower().endswith(SKIP_EXT)]
    vids.sort(key=lambda v: kb(v["size"]), reverse=True)
    return vids


def crawl_dirs(dirs, cap, depth=0):
    """Open movie directories in parallel and keep their video files.

    A movie folder holds the file directly; a series folder holds season
    folders, so descend one extra level when nothing playable was found.
    """
    if not dirs or cap <= 0:
        return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        got = list(ex.map(lambda d: (d, safe_listing(d["href"])), dirs[:cap]))
    files, deeper = [], []
    for d, inner in got:
        vids = videos_in(inner)
        if vids:
            keep = vids if len(vids) <= 6 else vids[:3]
            for i, v in enumerate(keep):
                files.append({"href": v["href"], "name": d["name"], "date": d["date"],
                              "size": v["size"], "part": i, "label": v["name"]})
        elif depth < 2:
            subs = [x for x in inner if x["dir"]]
            subs.sort(key=lambda s: s["date"], reverse=True)
            deeper.extend(subs[:8])
    if deeper and len(files) < cap:
        for f in crawl_dirs(deeper, cap - len(files), depth + 1):
            f["date"] = f.get("date") or ""
            files.append(f)
    return files


def folder_items(folder, cap, years, posters):
    files = []
    top = listing(folder["link"])
    dirs = [x for x in top if x["dir"]]
    for f in top:
        if not f["dir"] and f["name"].lower().endswith(VIDEO_EXT):
            files.append({"href": f["href"], "name": f["name"], "date": f["date"],
                          "size": f["size"], "part": 0})
    year_dirs = [d for d in dirs if YEAR_DIR.match(d["name"].strip())]
    if year_dirs:
        # folder -> year -> movie -> file
        year_dirs.sort(key=lambda d: d["date"], reverse=True)
        for yd in year_dirs[:years]:
            if len(files) >= cap:
                break
            try:
                subs = [x for x in listing(yd["href"]) if x["dir"]]
            except Exception:
                continue
            subs.sort(key=lambda d: d["date"], reverse=True)
            files.extend(crawl_dirs(subs, max(0, cap - len(files))))
    else:
        # flat folder -> movie -> file  (Documentary, WWE, Awards, Tutorials ...)
        dirs.sort(key=lambda d: d["date"], reverse=True)
        files.extend(crawl_dirs(dirs, max(0, cap - len(files))))

    items = []
    for f in files[:cap]:
        fname = folder["name"]
        title, year, quality = split_name(f["name"])
        if f.get("part"):
            title = "%s · %d" % (title, f["part"] + 1)
        quality = re.sub(r"\s{2,}", " ", quality)[:44] or (f["size"] or "")
        th = posters.get(norm(title), "")
        items.append([title, year, quality, fname, f["href"], th, epoch(f["date"])])
    return items


def keep_previous(path, new_count, min_ratio=0.5):
    """Refuse to overwrite a good catalogue with an empty or badly incomplete run.

    The Circle FTP hosts time out for minutes at a time; a failed crawl used to
    write a 0-folder file that then removed every Circle FTP row from ott.m3u.
    """
    try:
        prev = json.load(open(path, encoding="utf-8")).get("count") or 0
    except Exception:  # noqa: BLE001
        prev = 0
    if new_count == 0 or (prev and new_count < prev * min_ratio):
        print("kept previous %s (%d titles; this run got %d) - crawl incomplete"
              % (os.path.basename(path), prev, new_count), flush=True)
        return True
    return False


def safe_listing(url):
    try:
        return listing(url)
    except Exception:
        return []


def main():
    os.makedirs(CACHE, exist_ok=True)
    src = os.path.join(OUT, "circle.json")
    if not os.path.exists(src):
        print("circle.json missing - run circle.py first")
        return 2
    folders = json.load(open(src, encoding="utf-8"))["items"]
    posters = poster_map()
    print("folders: %d · known posters: %d" % (len(folders), len(posters)))

    out, total = [], 0
    for i, frow in enumerate(folders, 1):
        name, link, section = frow[0], frow[1], frow[2]
        folder = {"name": name, "link": link, "section": section}
        try:
            items = folder_items(folder, CAP, YEARS, posters)
        except Exception as e:
            print("  [%02d/%d] %-45s FAILED %s" % (i, len(folders), name[:45], e))
            continue
        if not items:
            print("  [%02d/%d] %-45s 0" % (i, len(folders), name[:45]))
            continue
        items.sort(key=lambda r: r[6], reverse=True)
        total += len(items)
        out.append({"name": name, "link": link, "section": section, "count": len(items), "items": items})
        print("  [%02d/%d] %-45s %d" % (i, len(folders), name[:45], len(items)))

    payload = {
        "generatedAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "count": total,
        "folders": out,
    }
    dest = os.path.join(OUT, "circle-folders.json")
    if keep_previous(dest, total):
        return 1
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print("wrote circle-folders.json (%d folders, %d titles)" % (len(out), total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
