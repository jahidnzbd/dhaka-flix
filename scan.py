#!/usr/bin/env python3
"""
DHAKA-FLIX catalogue builder.

Crawls the h5ai file server (server-rendered fallback table, no JS / no login),
then writes:
    docs/movies.json   - full catalogue (used by the web UI)
    docs/movies.m3u    - M3U playlist (used by OTT Navigator / IPTV players)
    docs/stats.json    - small summary
Only folders that changed since the last run are re-read (cache in .cache/).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import hashlib
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

DEFAULT_ROOT = "http://172.16.50.14/DHAKA-FLIX-14/"
MEDIA_EXT = {
    ".mkv", ".mp4", ".avi", ".m4v", ".mov", ".webm", ".ts", ".m2ts",
    ".mpg", ".mpeg", ".wmv", ".flv", ".divx", ".ogv", ".3gp",
}
SKIP_DIR = {"_h5ai", "@eadir", "$recycle.bin", "system volume information"}

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
POSTER_HINTS = ("a_al_", "poster", "folder", "cover", "thumb", "fanart", "backdrop",
                "landscape", "movie", "front")


# Artwork names the BDIX servers actually use next to a video:
#   000.jpg / 1.jpg / 01.png   DhakaFlix, YIFY-style folders
#   a_AL_.jpg / a_vl_.jpg / a_v1_.jpg / a._v1_.jpg / a11.jpg / a07_.jpg   poster variants
POSTER_RE = re.compile(
    r"^(?:0*\d{1,3}"
    r"|a[._]?(?:al|vl|v\d+|\d{1,3})_?"
    r"|www"
    r"|poster\d*|cover\d*|folder|thumb\d*|image\d*|img\d*|pic\d*|art|artwork)$"
)


def is_poster_name(name: str) -> bool:
    low = name.lower()
    stem = os.path.splitext(low)[0]
    if any(h in stem for h in POSTER_HINTS):
        return True
    # a lone image next to the video is almost always its artwork
    return bool(POSTER_RE.match(stem)) or stem in ("image", "img", "pic", "art", "artwork")

ROW_RE = re.compile(
    r'<tr><td class="fb-i">.*?<a href="([^"]+)">([^<]*)</a></td>'
    r'<td class="fb-d">([^<]*)</td><td class="fb-s">([^<]*)</td>',
    re.S,
)
FALLBACK_RE = re.compile(r'(?s)<div id="fallback">(.*?)</div></body>')

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DhakaFlixCatalog/1.0"


# ---------------------------------------------------------------- http layer
def fetch(url: str, timeout: int = 30, retries: int = 3) -> str:
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.6 * (attempt + 1))
    raise RuntimeError(f"{url} -> {last}")


def parse_rows(html: str) -> list[dict]:
    m = FALLBACK_RE.search(html)
    block = m.group(1) if m else html
    out = []
    for href, name, date, size in ROW_RE.findall(block):
        name = name.strip()
        if not name or name.lower() == "parent directory":
            continue
        out.append({"href": href, "name": name, "date": date.strip(), "size": size.strip()})
    return out


def origin_of(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


def join_url(root: str, href: str) -> str:
    if href.startswith("http://") or href.startswith("https://"):
        return href
    if href.startswith("/"):
        return origin_of(root) + href
    return urllib.parse.urljoin(root, href)


# ---------------------------------------------------------------- cache
class Cache:
    def __init__(self, path: str):
        self.path = path
        self.data: dict[str, dict] = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception:  # noqa: BLE001
                self.data = {}

    def get(self, url: str):
        e = self.data.get(url)
        return e["rows"] if e else None

    def put(self, url: str, rows: list[dict], sig: str):
        self.data[url] = {"sig": sig, "rows": rows, "t": int(time.time())}

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f)
        os.replace(tmp, self.path)


# ---------------------------------------------------------------- crawl
def crawl(root: str, cache: Cache, workers: int, max_depth: int,
          include: list[str] | None, verbose: bool) -> tuple[list[dict], list[str]]:
    root = root if root.endswith("/") else root + "/"
    files: list[dict] = []
    errors: list[str] = []
    seen: set[str] = set()
    level = [(root, 0, "")]
    total_folders = 0

    while level:
        nxt = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {}
            for url, depth, trail in level:
                if url in seen:
                    continue
                seen.add(url)
                futs[pool.submit(read_folder, url, cache)] = (url, depth, trail)
            for fut in as_completed(futs):
                url, depth, trail = futs[fut]
                total_folders += 1
                try:
                    rows = fut.result()
                except Exception as e:  # noqa: BLE001
                    errors.append(str(e))
                    continue
                for row in rows:
                    href, name = row["href"], row["name"]
                    is_dir = href.endswith("/")
                    child_url = join_url(root, href)
                    child_trail = f"{trail}/{name}" if trail else name
                    if is_dir:
                        if name.lower() in SKIP_DIR:
                            continue
                        if include and depth == 0:
                            low = name.lower()
                            if not any(k in low for k in include):
                                continue
                        if depth + 1 <= max_depth:
                            nxt.append((child_url, depth + 1, child_trail))
                    else:
                        ext = os.path.splitext(name)[1].lower()
                        if ext in IMAGE_EXT and is_poster_name(name):
                            files.append({
                                "name": name, "url": child_url, "path": child_trail,
                                "depth": depth, "date": row["date"],
                                "sizeText": row["size"], "size": parse_size(row["size"]),
                                "ext": ext.lstrip("."), "kind": "image",
                            })
                            continue
                        if ext not in MEDIA_EXT:
                            continue
                        files.append({
                            "name": name,
                            "url": child_url,
                            "path": child_trail,
                            "depth": depth,
                            "date": row["date"],
                            "sizeText": row["size"],
                            "size": parse_size(row["size"]),
                            "ext": ext.lstrip("."),
                            "kind": "video",
                        })
        if verbose:
            print(f"  depth {level[0][1]}: {len(level)} folders, files so far {len(files)}", flush=True)
        level = sorted(set(nxt))
    if verbose:
        print(f"  crawled {total_folders} folders", flush=True)
    return files, errors


def read_folder(url: str, cache: Cache) -> list[dict]:
    rows = cache.get(url)
    if rows is not None:
        return rows
    rows = parse_rows(fetch(url))
    cache.put(url, rows, "")
    return rows


def parse_size(txt: str) -> int:
    if not txt:
        return 0
    m = re.match(r"\s*([\d.,]+)\s*([KMGTP]i?B|B)?", txt, re.I)
    if not m:
        return 0
    try:
        val = float(m.group(1).replace(",", ""))
    except ValueError:
        return 0
    unit = (m.group(2) or "B").upper().rstrip("B").rstrip("I")
    mult = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4, "P": 1024**5}
    return int(val * mult.get(unit, 1))


# ---------------------------------------------------------------- naming
QUALITY_RE = re.compile(r"\b(2160p|1440p|1080p|720p|576p|480p|360p|4k|uhd|hdrip|hdtc)\b", re.I)
SOURCE_RE = re.compile(r"\b(web[- ]?dl|webrip|web|blu[- ]?ray|bdrip|brrip|dvdrip|dvdscr|hdcam|camrip|cam|predvd|hdtv|hdrip|remux)\b", re.I)
CODEC_RE = re.compile(r"\b(x264|x265|h\.?264|h\.?265|hevc|avc|av1|10bit)\b", re.I)
LANG_WORDS = ["hindi", "tamil", "telugu", "malayalam", "kannada", "english", "dubbed",
              "dual audio", "multi audio", "bengali", "punjabi", "esub", "esubs", "subs"]
YEAR_RE = re.compile(r"(?:^|[\s(\[{._-])((?:19[5-9]\d|20[0-2]\d))(?:[\s)\]}_.-]|$)")

# release-group / site / codec noise that never belongs in a title
JUNK_WORDS = (
    "uncut extended remastered restored uncensored "
    "full movie fullmovie full length watch online free download hdrip hq "
    "ac3 ddp ddp5 1 dd5 1 dts aac aac2 0 xvid divx avi mkv hevc 10bit "
    "700mb 400mb 300mb 500mb 1gb 2gb 1 4gb 1 3gb 900mb 800mb 250mb 200mb "
    "esub esubs msub msubs softsub hardsub subs sub "
    "tcr webdl netflix amazon prime hotstar zee5 sonyliv jiocinema aha youtube "
    "telegram site "
).split()
JUNK_SITES = (
    "torrent torrents moviesda isaimini kuttymovies tamilyogi filmyzilla 9xmovies hdhub4u "
    "vegamovies katmoviehd mkvcinemas tamilblasters tamilrockers 1tamilmv moviez btmoviez "
    "teamtolly mastitorrents tdm www com net org in telegram sample"
).split()
JUNK_ONLY = re.compile(
    r"^[\s\-–—|/\[\](){}.,:]*(?:"
    + "|".join(re.escape(w) for w in sorted(set(JUNK_WORDS + JUNK_SITES), key=len, reverse=True))
    + r")[\s\-–—|/\[\](){}.,:0-9]*$", re.I)


def clean_text(s: str) -> str:
    s = s.replace("\u00a0", " ")
    s = re.sub(r"[._]+", " ", s)
    s = re.sub(r"\s*-\s*", " - ", s)
    s = re.sub(r"\s+", " ", s).strip(" -_.")
    return s


def split_name(folder_or_file: str) -> str:
    base = folder_or_file
    ext = os.path.splitext(base)[1]
    if ext.lower() in MEDIA_EXT:
        base = base[: -len(ext)]
    return base


TAG_CUT = re.compile(
    r"(?<![A-Za-z])(?:"
    r"2160p|1440p|1080p|720p|576p|480p|360p|4k|uhd|"
    r"web[- ]?dl|webrip|webrip|blu[- ]?ray|brrip|bdrip|bd25|dvdrip|dvdscr\w*|"
    r"hdtv|hdcam|camrip|predvd|dthrip|hq|"
    r"x264|x265|h\.?264|h\.?265|hevc|av1|10bit|"
    r"aac|ac3|ddp|dts|mp3|"
    r"\d{3,4}\s?m[bB]|\d(?:[.,]\d)?\s?[gG][bB]|"
    r"hindi|tamil|telugu|malayalam|kannada|bengali|marathi|punjabi|"
    r"dubbed|dual audio|multi audio|esubs?|uncut"
    r")(?![A-Za-z])", re.I)

STOP_TRAILING = set(JUNK_WORDS) | set(JUNK_SITES) | {
    "proper", "exclusive", "lotus", "1cd", "2cd", "3cd", "dvdscr", "dthrip",
    "bdrip", "blu", "rayrip", "ray", "rip", "mp3", "team", "telly", "tellytorrents",
    "deep1007", "mtr", "dmv", "rockstar", "hindi", "tamil", "telugu", "malayalam",
    "kannada", "bengali", "english", "punjabi", "marathi", "dubbed", "audio",
    "proper", "print", "quality", "new", "full", "theatre", "theatrical",
}
STOP_TOKEN_RE = re.compile(r"[^0-9A-Za-z]+")


TECH_TOKENS = {
    "rip", "dvdrip", "dvdscr", "bdrip", "brrip", "webrip", "hdtv", "hdcam", "camrip",
    "x264", "x265", "h264", "h265", "hevc", "avc", "av1", "10bit", "aac", "ac3",
    "ddp", "dts", "mp3", "1cd", "2cd", "3cd", "cd1", "cd2", "cd", "mb", "gb",
    "lotus", "print", "esub", "esubs", "msub", "sub", "subs", "dual", "multi",
    "audio", "dubbed", "quality", "proper", "uncut", "extended", "remastered",
    "hindi", "tamil", "telugu", "malayalam", "kannada", "bengali", "marathi",
    "punjabi", "english", "blu", "ray", "rayrip", "team", "exclusive", "pre",
    "untouched", "internal", "dubbed", "mov", "com", "www", "net", "org",
}


def is_junk_segment(seg: str) -> bool:
    if JUNK_ONLY.match(seg):
        return True
    words = [w for w in STOP_TOKEN_RE.split(seg.lower()) if w]
    if not words or len(words) > 5:
        return False
    if all(w in STOP_TRAILING or w.isdigit() for w in words):
        return True
    if any(w.endswith("rip") or w.endswith("cdrip") for w in words):
        return True
    return any(w in TECH_TOKENS for w in words)


def strip_trailing_stop(title: str) -> str:
    parts = title.split()
    while len(parts) > 1:
        tail = STOP_TOKEN_RE.sub("", parts[-1]).lower()
        if tail and tail in STOP_TRAILING:
            parts.pop()
        else:
            break
    return " ".join(parts)


def normalise(name: str) -> dict:
    raw = clean_text(split_name(name))
    raw = raw.replace("{", "(").replace("}", ")")

    years = [m.group(1) for m in YEAR_RE.finditer(raw)]
    year = years[-1] if years else ""

    quality = ""
    mq = QUALITY_RE.search(raw)
    if mq:
        q = mq.group(1).lower()
        quality = "4K" if q in ("4k", "uhd") else q
    src = ""
    ms = SOURCE_RE.search(raw)
    if ms:
        src = ms.group(1).upper().replace(" ", "-")
    codec = ""
    mc = CODEC_RE.search(raw)
    if mc:
        codec = mc.group(1).upper().replace(" ", "").replace(".", "")
    langs = []
    low = raw.lower()
    for w in LANG_WORDS:
        if len(w) > 4 and w in low:
            langs.append(w.title())

    title = raw
    # cut everything from the first strong release tag onwards
    cut = TAG_CUT.search(title)
    if cut and cut.start() >= 3:
        title = title[: cut.start()]
    # drop bracketed blocks that are pure tags/junk
    title = re.sub(r"[\[({][^\[\](){}]*[\])}]",
                   lambda m: "" if JUNK_ONLY.match(m.group(0)) or re.search(
                       r"\b(?:" + "|".join(JUNK_WORDS) + r")\b", m.group(0), re.I) or
                   re.fullmatch(r"[\s(\[{]*\d{4}[\s)\]}]*", m.group(0)) else m.group(0),
                   title, flags=re.I)
    # remove junk-only " - " segments (release groups, site names, audio tags)
    segs = [s for s in re.split(r"\s+[-–—]\s+", title) if s.strip()]
    if segs:
        clean = [s for s in segs if not is_junk_segment(s)]
        kept = clean if clean else segs[:1]
        title = " - ".join(kept)
    # drop stray junk tokens anywhere
    title = re.sub(r"\b(?:" + "|".join(re.escape(w) for w in JUNK_WORDS) + r")\b", " ", title, flags=re.I)
    title = re.sub(r"\s*[\[\](){}]\s*", " ", title)
    # peel trailing year / language / rip tags until stable
    for _ in range(3):
        before = title
        title = re.sub(r"[\s(\[-]*\b(?:19[5-9]\d|20[0-2]\d)\b[\s)\]_-]*$", "", title)
        title = strip_trailing_stop(title)
        title = re.sub(r"\s*[-–—|]+\s*$", "", title)
        if title == before:
            break
    title = re.sub(r"\s{2,}", " ", title).strip(" -_.,:[]()")
    if not title:
        title = raw
    sort_title = re.sub(r"^(the|a|an)\s+", "", title, flags=re.I).lower()

    return {"title": title, "sortTitle": sort_title, "year": year,
            "quality": quality, "source": src, "codec": codec, "langs": langs, "raw": raw}


# ---------------------------------------------------------------- build
def build(files: list[dict], root: str) -> list[dict]:
    # group files by their movie folder (parent of the file)
    groups: dict[str, list[dict]] = {}
    files = sorted(files, key=lambda x: (x["path"].lower(), x["name"].lower()))
    for f in files:
        parent = f["path"].rsplit("/", 1)[0] if "/" in f["path"] else f["path"]
        groups.setdefault(parent, []).append(f)

    movies = []
    for parent, items in groups.items():
        images = [i for i in items if i.get("kind") == "image"]
        items = [i for i in items if i.get("kind") != "image"]
        if not items:
            continue
        items.sort(key=lambda x: x["size"], reverse=True)
        main = items[0]
        poster = pick_poster(images)
        folder_name = parent.rsplit("/", 1)[-1]
        meta = normalise(folder_name if folder_name else main["name"])
        if len(items) == 1 and (not meta["title"] or len(meta["title"]) < 2
                                or meta["title"].lower() in ("sample", "movies", "movie")):
            # folder gives nothing useful -> fall back to the file name
            meta = normalise(main["name"])
        parts = parent.split("/")
        category = parts[0] if parts else ""
        # only a real grouping folder counts (movie folder itself is the last segment)
        sub = parts[1] if len(parts) >= 3 else ""
        mtime = 0
        md = main.get("date") or ""
        try:
            mtime = int(datetime.strptime(md, "%Y-%m-%d %H:%M")
                        .replace(tzinfo=timezone.utc).timestamp())
        except Exception:  # noqa: BLE001
            mtime = 0
        movies.append({
            **meta,
            "category": category,
            "sub": sub,
            "url": main["url"],
            "file": main["name"],
            "ext": main["ext"],
            "size": main["size"],
            "sizeText": main["sizeText"],
            "date": md,
            "ts": mtime,
            "poster": poster,
            "streams": [{"file": i["name"], "url": i["url"], "size": i["size"]} for i in items],
        })

    movies = dedupe(movies)
    # newest first, then A-Z (url tie-break keeps output byte-stable)
    movies.sort(key=lambda m: (-m["ts"], m["sortTitle"], m["url"]))
    return movies


def pick_poster(images: list[dict]) -> str:
    """Best artwork file in a movie folder, as a server URL ('' when none)."""
    if not images:
        return ""

    def rank(img):
        low = img["name"].lower()
        score = 0
        if "a_al_" in low:
            score += 50
        if "poster" in low:
            score += 40
        if "a_vl_" in low or re.match(r"a[._]?v?\d+_?", low):
            score += 15
        if "folder" in low or "cover" in low:
            score += 30
        if "thumb" in low:
            score += 20
        if "fanart" in low or "backdrop" in low or "landscape" in low:
            score -= 30  # wide art, poor fit for a portrait card
        return (score, -img["size"])

    return sorted(images, key=rank, reverse=True)[0]["url"]


def dedupe(movies: list[dict]) -> list[dict]:
    """Same film, several cuts/qualities -> one card, largest file wins."""
    buckets: dict[tuple, list[dict]] = {}
    for m in movies:
        buckets.setdefault((m["sortTitle"], m["year"]), []).append(m)
    out = []
    for group in buckets.values():
        group.sort(key=lambda m: (-m["size"], m["url"]))
        win = dict(group[0])
        win["versions"] = len(group)
        out.append(win)
    return out


def is_year_bucket(sub: str) -> bool:
    """Folders like '(2013)', '1995 & Before', '(2013) 1080p' are year buckets, not genres."""
    s = sub.strip()
    return bool(re.match(r"^[\s(]*\d{4}", s)) or "& before" in s.lower()


def mirror_posters(movies: list[dict], out_dir: str, per_cat: int = 80,
                   latest_n: int = 40, width: int = 240, workers: int = 8) -> int:
    """Download artwork for the cards people actually see, shrink it, store it in
    docs/thumbs. The TV page is https, so http artwork cannot be hot-linked."""
    try:
        from PIL import Image
        import io as _io
    except Exception as e:  # noqa: BLE001
        print(f"  thumbs skipped: Pillow missing ({e})")
        return 0

    thumb_dir = os.path.join(out_dir, "thumbs")
    os.makedirs(thumb_dir, exist_ok=True)

    featured = movies[:latest_n]
    seen = set(m["url"] for m in featured)
    per: dict[str, int] = {}
    for m in movies:
        c = m["category"]
        if per.get(c, 0) >= per_cat:
            continue
        if m["url"] in seen or not m.get("poster"):
            continue
        per[c] = per.get(c, 0) + 1
        featured.append(m)
        seen.add(m["url"])

    wanted = [m for m in featured if m.get("poster")]
    # Only files this script itself creates (sha1-16 .jpg) may ever be pruned.
    # Circle (c-*) and CTG (t-*) posters are owned by circle_catalog.py /
    # ctg_catalog.py - deleting them here wipes their artwork from the repo.
    OWN_RE = re.compile(r"^[0-9a-f]{16}\.jpg$")
    have = {f for f in os.listdir(thumb_dir) if OWN_RE.match(f)}

    def name_for(m):
        return hashlib.sha1(m["poster"].encode("utf-8")).hexdigest()[:16] + ".jpg"

    todo = [m for m in wanted if name_for(m) not in have]

    def one(m):
        fn = name_for(m)
        path = os.path.join(thumb_dir, fn)
        try:
            req = urllib.request.Request(m["poster"], headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=25) as r:
                raw = r.read()
            im = Image.open(_io.BytesIO(raw)).convert("RGB")
            w, h = im.size
            if not h:
                return None
            target_h = int(width * 3 / 2)
            scale = max(width / w, target_h / h)
            im = im.resize((max(1, int(w * scale + .5)), max(1, int(h * scale + .5))), Image.LANCZOS)
            left = (im.size[0] - width) // 2
            top = (im.size[1] - target_h) // 2
            im = im.crop((left, top, left + width, top + target_h))
            im.save(path, "JPEG", quality=78, optimize=True, progressive=True)
            return fn
        except Exception:  # noqa: BLE001
            return None

    got = {}
    if todo:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(one, m): m for m in todo}
            for fut in as_completed(futs):
                fn = fut.result()
                if fn:
                    got[futs[fut]["url"]] = fn

    keep = set()
    for m in wanted:
        fn = name_for(m)
        if os.path.exists(os.path.join(thumb_dir, fn)):
            m["thumb"] = f"thumbs/{fn}"
            keep.add(fn)
        else:
            m["thumb"] = ""

    # prune artwork that dropped out of the featured window, keeps the repo small
    removed = 0
    for fn in have - keep:
        try:
            os.remove(os.path.join(thumb_dir, fn))
            removed += 1
        except OSError:
            pass
    print(f"  thumbs: {len(got)} new, {len(keep)} kept, {removed} pruned", flush=True)
    return len(keep)


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "misc"


def write_m3u(movies: list[dict], path: str, root: str):
    lines = ["#EXTM3U"]
    for m in movies:
        label = m["title"]
        bits = [m["year"], m["quality"]] if m["year"] or m["quality"] else []
        if bits:
            label += f" ({' '.join([b for b in bits if b])})"
        group = m["category"] or "Movies"
        sub = m.get("sub") or ""
        if sub and not is_year_bucket(sub) and len(sub) <= 24 and not TAG_CUT.search(sub):
            group = f"{group} - {sub}"
        logo = ""
        lines.append(f'#EXTINF:-1 group-title="{group}" tvg-name="{label}",{label}')
        if logo:
            lines.append(logo)
        lines.append(m["url"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def load_extras(out_dir: str) -> list[dict]:
    """Hand-added titles from docs/extras.json (not on the DhakaFlix server).

    Rows use the same layout as movies.json (dicts with named keys also work),
    so they flow into movies.json, movies.m3u, m3u/<category>.m3u, new.m3u,
    kodi.m3u and ott.m3u. They are put IN FRONT of the crawled catalogue, which
    is what keeps a pinned title at the top of "new" after every rescan.
    """
    path = os.path.join(out_dir, "extras.json")
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:  # noqa: BLE001
        print(f"  extras skipped: {path}: {e}")
        return []
    rows = data.get("movies") if isinstance(data, dict) else data
    out = []
    for r in rows or []:
        if isinstance(r, dict):
            r = [r.get("title", ""), r.get("year", ""), r.get("quality", ""),
                 r.get("category", "Movies"), r.get("url", ""), r.get("sizeText", ""),
                 r.get("date", ""), r.get("ts", 0), r.get("versions", 1),
                 r.get("ext", ""), r.get("poster", ""), r.get("thumb", "")]
        r = list(r) + [""] * (12 - len(r))
        title, url = str(r[0] or "").strip(), str(r[4] or "").strip()
        if not title or not url:
            continue
        date = str(r[6] or "")
        try:
            ts = int(r[7] or 0)
        except Exception:  # noqa: BLE001
            ts = 0
        if not ts and date:
            try:
                ts = int(datetime.strptime(date, "%Y-%m-%d %H:%M")
                         .replace(tzinfo=timezone.utc).timestamp())
            except Exception:  # noqa: BLE001
                ts = 0
        out.append({
            "title": title,
            "sortTitle": re.sub(r"^(the|a|an)\s+", "", title, flags=re.I).lower(),
            "year": str(r[1] or ""), "quality": str(r[2] or ""),
            "category": str(r[3] or "Movies"), "url": url,
            "sizeText": str(r[5] or ""), "date": date, "ts": ts,
            "versions": int(r[8] or 1), "ext": str(r[9] or ""),
            "poster": str(r[10] or ""), "thumb": str(r[11] or ""),
            "pinned": True,
            "streams": [{"file": url.rsplit("/", 1)[-1], "url": url, "size": 0}],
        })
    return out


def main():
    # keep non-ASCII titles safe when launched from a task with a legacy code page
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass

    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--out", default="docs")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--max-depth", type=int, default=6)
    ap.add_argument("--include", default="", help="comma separated root folder filters")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--thumbs-per-cat", type=int, default=300,
                    help="mirror artwork for the newest N titles per category (0 = off)")
    ap.add_argument("--thumbs-latest", type=int, default=60,
                    help="always mirror artwork for the newest N titles overall")
    ap.add_argument("--allow-shrink", action="store_true",
                    help="publish even if the catalogue lost more than 20%% of its titles")
    args = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.join(here, args.out)
    cache_path = os.path.join(here, ".cache", "listings.json")
    cache = Cache(cache_path) if not args.no_cache else Cache(os.path.join(here, ".cache", "none.json"))

    include = [x.strip().lower() for x in args.include.split(",") if x.strip()] or None
    t0 = time.time()
    if not args.quiet:
        print(f"crawling {args.root} ...", flush=True)
    files, errors = crawl(args.root, cache, args.workers, args.max_depth, include,
                          verbose=not args.quiet)
    movies = build(files, args.root)
    # hand-added titles (docs/extras.json) go in front so a pinned title
    # stays at the top of "new" on every rescan
    extras = load_extras(out_dir)
    if extras:
        have = {m["url"] for m in movies}
        fresh = [m for m in extras if m["url"] not in have]
        movies = fresh + movies
        if fresh:
            print(f"  extras: {len(fresh)} hand-added title(s) pinned to the top", flush=True)
    if args.thumbs_per_cat > 0:
        mirror_posters(movies, out_dir, per_cat=args.thumbs_per_cat,
                       latest_n=args.thumbs_latest)

    os.makedirs(out_dir, exist_ok=True)
    gen = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # compact payload for the TV web app (short keys keep it small)
    cats: dict[str, int] = {}
    for m in movies:
        cats[m["category"]] = cats.get(m["category"], 0) + 1
    compact = [[m["title"], m["year"], m["quality"], m["category"],
                m["url"], m["sizeText"], m["date"], m["ts"], m.get("versions", 1),
                m["ext"], m.get("poster", ""), m.get("thumb", "")] for m in movies]
    payload = {
        "generatedAt": gen,
        "root": args.root,
        "count": len(movies),
        "categories": [{"name": k, "count": v} for k, v in
                       sorted(cats.items(), key=lambda kv: -kv[1])],
        "movies": compact,
    }
    movies_path = os.path.join(out_dir, "movies.json")
    unchanged = False
    old = None
    if os.path.exists(movies_path):
        try:
            with open(movies_path, "r", encoding="utf-8") as f:
                old = json.load(f)
            if old.get("movies") == compact and old.get("root") == args.root:
                unchanged = True
                payload["generatedAt"] = old.get("generatedAt", gen)
        except Exception:  # noqa: BLE001
            unchanged = False

    # safety net: never replace a good catalogue with a half-empty crawl
    # (server unreachable, network hiccup, or someone moved folders)
    old_count = (old or {}).get("count", 0) or 0
    if old_count > 200 and len(movies) < old_count * 0.8 and not args.allow_shrink:
        print(json.dumps({"error": "catalogue shrank too much, keeping previous copy",
                          "old": old_count, "new": len(movies)}))
        return 3

    if not unchanged:
        with open(movies_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))

    write_m3u(movies, os.path.join(out_dir, "movies.m3u"), args.root)
    m3u_dir = os.path.join(out_dir, "m3u")
    os.makedirs(m3u_dir, exist_ok=True)
    for cat in cats:
        slug = slugify(cat)
        write_m3u([m for m in movies if m["category"] == cat],
                  os.path.join(m3u_dir, f"{slug}.m3u"), args.root)

    stats = {
        "generatedAt": payload["generatedAt"],
        "count": len(movies),
        "categories": cats,
        "foldersScanned": len(cache.data),
        "errors": errors[:20],
        "seconds": round(time.time() - t0, 1),
    }
    if not unchanged:
        with open(os.path.join(out_dir, "stats.json"), "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
    cache.save()

    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())

