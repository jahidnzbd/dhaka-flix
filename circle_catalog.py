#!/usr/bin/env python3
"""Circle FTP (BDIX) catalogue for the Dhaka Flix TV app.

The site's public API (no login needed) publishes:
    /api/index-links              folder tree  -> folder shortcuts
    /api/posts?page=N&order=desc  newest posts (54k total)
    /api/posts/<id>               detail, where "content" is the direct file URL
    /uploads/<image>              poster

We keep the newest N posts that carry a real video file, mirror their posters
(the app is https, the artwork is http) and write one compact JSON.

Run:  python circle_catalog.py [N]        (default 1200)
"""
import io
import json
import os
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import quote

sys.stdout.reconfigure(encoding="utf-8")

API = "http://new.circleftp.net:5000/api"
IMG = "http://new.circleftp.net:5000/uploads/"
UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs")
WANT = int(sys.argv[1]) if len(sys.argv) > 1 else 1200
VIDEO_EXT = (".mkv", ".mp4", ".avi", ".webm", ".mov", ".m4v")


def get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def get_json(url, timeout=25):
    return json.loads(get(url, timeout).decode("utf-8", "replace"))


def list_posts(want):
    """Newest first, a page at a time, until we have `want` candidates."""
    out, page = [], 1
    while len(out) < want and page <= 400:
        try:
            d = get_json(f"{API}/posts?page={page}&limit=100&order=desc")
        except Exception as e:  # noqa: BLE001
            print(f"  list page {page} failed: {e}", flush=True)
            break
        posts = d.get("posts") or []
        if not posts:
            break
        out.extend(posts)
        pg = d.get("pagination") or {}
        if page >= int(pg.get("pages") or 1):
            break
        page += 1
    return out[:want]


def detail(post):
    """Return (post, direct video url, category names) or None."""
    try:
        d = get_json(f"{API}/posts/{post['id']}")
    except Exception:  # noqa: BLE001
        return None
    raw = d.get("content")
    if isinstance(raw, list):
        cand = [x for x in raw if isinstance(x, str) and x.lower().endswith(VIDEO_EXT)]
        url = cand[0].strip() if cand else ""
    elif isinstance(raw, str):
        url = raw.strip()
    else:
        url = ""
    if not url or url.startswith("/api/") or not url.lower().endswith(VIDEO_EXT):
        return None
    cats = [c.get("name") for c in (d.get("categories") or []) if c.get("name")]
    cats = [c for c in cats if c not in ("Featured Post",)]
    return (post, url, cats)


def poster(post):
    name = post.get("imageSm") or post.get("image")
    if not name:
        return ""
    fn = "%s.jpg" % re.sub(r"[^a-f0-9]", "", name.split(".")[0])[:16]
    if len(fn) < 8:
        fn = "%s.jpg" % re.sub(r"[^a-z0-9]", "", name.lower())[:24]
    path = os.path.join(OUT, "thumbs", "c-" + fn)
    rel = "thumbs/c-" + fn
    if os.path.exists(path):
        return rel
    try:
        raw = get(IMG + quote(name, safe=""), timeout=25)
        from PIL import Image
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        w, h = im.size
        if not h or not w:
            return ""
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


def keep_previous(path, new_count, min_ratio=0.5):
    """Refuse to overwrite a good catalogue with an empty or badly incomplete run.

    The BDIX hosts are unreachable for minutes at a time; a failed crawl used to
    write a 0-title file that then wiped every Circle row out of ott.m3u.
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


def clean(title, name, year):
    t = name or title
    t = re.sub(r"\.(mkv|mp4|avi|webm|mov|m4v)$", "", t or "", flags=re.I)
    t = re.sub(r"[._]+", " ", t)
    t = re.sub(r"\s*[-–]\s*$", "", t).strip()
    t = re.sub(r"\s{2,}", " ", t)
    return t[:90]


def main():
    os.makedirs(os.path.join(OUT, "thumbs"), exist_ok=True)
    print(f"listing newest {WANT} posts...", flush=True)
    posts = list_posts(WANT)
    print(f"  got {len(posts)} posts", flush=True)

    with ThreadPoolExecutor(max_workers=16) as pool:
        found = [r for r in pool.map(detail, posts) if r]
    print(f"  playable files: {len(found)}", flush=True)

    with ThreadPoolExecutor(max_workers=16) as pool:
        pix = list(pool.map(lambda r: poster(r[0]), found))

    rows, seen = [], set()
    for (post, url, cats), pic in zip(found, pix):
        if url in seen:
            continue
        seen.add(url)
        title = clean(post.get("title"), post.get("name"), post.get("year"))
        year = post.get("year") or ""
        quality = post.get("quality") or ""
        cat = cats[-1] if cats else (cats[0] if cats else "Circle FTP")
        ts = 0
        try:
            ts = int(datetime.fromisoformat(post["createdAt"].replace("Z", "+00:00")).timestamp())
        except Exception:  # noqa: BLE001
            pass
        rows.append([title, year, quality, cat, url, pic, ts])

    rows.sort(key=lambda r: -r[6])
    # folders stay in circle.json; this file is the playable catalogue
    payload = {
        "generatedAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "count": len(rows),
        "items": rows,
    }
    dest = os.path.join(OUT, "circle-items.json")
    if keep_previous(dest, len(rows)):
        return 1
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print("wrote circle-items.json (%d titles, %d posters)" % (len(rows), sum(1 for r in rows if r[5])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
