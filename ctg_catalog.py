#!/usr/bin/env python3
"""CTGMovies (BDIX) catalogue for the Dhaka Flix TV app.

Listing pages  : https://ctgmovies.com/movies?page=N   (server-rendered cards)
Movie page     : https://ctgmovies.com/movies/<slug>   -> public https .mp4 links
Posters        : the site's own /imgcache/*.webp with a tmdb fallback

Nothing here is behind a login: the site's *player* asks for sign-in, but the
file links it publishes are plain HTTPS MP4s that any player can open.

Run:  python ctg_catalog.py [pages]      (default 8 pages)
"""
import io
import json
import os
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urljoin

sys.stdout.reconfigure(encoding="utf-8")

BASE = "https://ctgmovies.com"
UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs")
PAGES = int(sys.argv[1]) if len(sys.argv) > 1 else 8

CARD_RE = re.compile(
    r'href="/movies/([^"]+)"(?:(?!href="/movies/).){0,1200}?'
    r'<img src="([^"]+)"(?:(?!href="/movies/).){0,200}?'
    r'(?:data-fallback="([^"]+)")?(?:(?!href="/movies/).){0,200}?alt="([^"]*)"'
    r'(?:(?!href="/movies/).){0,600}?>(\d{4})<',
    re.S,
)
FILE_RE = re.compile(r'https://(?:movie|ftp)\.ctgfun\.com/[^"\'\s\\<>]+?\.mp4', re.I)
TITLE_RE = re.compile(r"(?is)<h1[^>]*>(.{0,140}?)</h1>")


def keep_previous(path, new_count, min_ratio=0.5):
    """Refuse to overwrite a good catalogue with an empty or badly incomplete run."""
    try:
        prev = json.load(open(path, encoding="utf-8")).get("count") or 0
    except Exception:  # noqa: BLE001
        prev = 0
    if new_count == 0 or (prev and new_count < prev * min_ratio):
        print("kept previous %s (%d titles; this run got %d) - crawl incomplete"
              % (os.path.basename(path), prev, new_count), flush=True)
        return True
    return False


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def text(url, timeout=30):
    return get(url, timeout).decode("utf-8", "replace")


def listing(page):
    html = text("https://ctgmovies.com/movies?page=%d" % page)
    out, seen = [], set()
    for m in re.finditer(r'href="/movies/([^"]+)"', html):
        slug = m.group(1)
        if slug in seen: continue
        seen.add(slug)
        chunk = html[m.start():m.start() + 1800]
        img = re.search(r'<img src="([^"]+)"', chunk)
        fb = re.search(r'data-fallback="([^"]+)"', chunk)
        alt = re.search(r'alt="([^"]*)"', chunk)
        yr = re.findall(r">(\d{4})<", chunk)
        title = (alt.group(1) if alt else slug).replace("&amp;", "&").strip()
        poster = fb.group(1) if fb else (img.group(1) if img else "")
        out.append({"slug": slug, "poster": urljoin(BASE, poster), "title": title, "year": yr[0] if yr else ""})
    return out


def mirror_poster(url, name):
    fn = "t-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] + ".jpg"
    path = os.path.join(OUT, "thumbs", fn)
    rel = "thumbs/" + fn
    if os.path.exists(path):
        return rel
    try:
        raw = get(url, timeout=25)
        from PIL import Image
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = im.size
        tw, th = 240, 360
        scale = max(tw / w, th / h)
        im = im.resize((max(1, int(w * scale + .5)), max(1, int(h * scale + .5))), Image.LANCZOS)
        left = (im.size[0] - tw) // 2
        top = (im.size[1] - th) // 2
        im = im.crop((left, top, left + tw, top + th))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        im.save(path, "JPEG", quality=78, optimize=True, progressive=True)
        return rel
    except Exception:  # noqa: BLE001
        return ""


def movie(item):
    """Fetch the movie page and return (item, best mp4 url, title)."""
    try:
        html = text(f"{BASE}/movies/{item['slug']}")
    except Exception:  # noqa: BLE001
        return None
    urls = [u for u in FILE_RE.findall(html) if "/.hls/" not in u]
    if not urls:
        return None
    # the biggest file is the full movie, not a trailer/teaser
    urls.sort(key=len, reverse=True)
    m = TITLE_RE.search(html)
    title = item["title"]
    if m:
        raw = re.sub(r"<[^>]+>", "", m.group(1))
        raw = re.sub(r"\s+", " ", raw).strip()
        raw = re.sub(r"\s*\(\d{4}\)\s*$", "", raw).strip()
        if len(raw) > len(title):
            title = raw
    return (item, urls[0], title)


def main():
    os.makedirs(os.path.join(OUT, "thumbs"), exist_ok=True)
    items, seen = [], set()
    for p in range(1, PAGES + 1):
        try:
            got = listing(p)
        except Exception as e:  # noqa: BLE001
            print(f"  page {p} failed: {e}", flush=True)
            break
        if not got:
            break
        for it in got:
            if it["slug"] in seen:
                continue
            seen.add(it["slug"])
            items.append(it)
        print(f"  page {p}: +{len(got)} (total {len(items)})", flush=True)

    with ThreadPoolExecutor(max_workers=14) as pool:
        found = [r for r in pool.map(movie, items) if r]
    print(f"  playable files: {len(found)}", flush=True)

    with ThreadPoolExecutor(max_workers=14) as pool:
        pix = list(pool.map(lambda r: mirror_poster(r[0]["poster"], r[0]["slug"]), found))

    rows = []
    for (item, url, title), pic in zip(found, pix):
        rows.append([title, item["year"], "", "CTG Movies", url, pic, 0])
    payload = {
        "generatedAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "count": len(rows),
        "items": rows,
    }
    dest = os.path.join(OUT, "ctg.json")
    if keep_previous(dest, len(rows)):
        return 1
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print("wrote ctg.json (%d titles, %d posters)" % (len(rows), sum(1 for r in rows if r[5])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
