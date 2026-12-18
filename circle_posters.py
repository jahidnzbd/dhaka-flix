#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fill in the missing Circle FTP posters.

circle_folders.py walks the FTP index and only knows file names. The site's own
post API does carry artwork, so this script harvests the post index (title ->
image), matches it against the folder catalogue and mirrors the poster into
docs/thumbs/p-<hash>.jpg, then writes the paths back into circle-folders.json.
The title -> poster map is kept in docs/posters.json so the next crawl gets the
artwork for free.

Run:  python circle_posters.py [max_pages]
"""
import concurrent.futures
import hashlib
import io
import json
import os
import re
import sys
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

BASE = "http://new.circleftp.net:5000"
UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "docs")
THUMBS = os.path.join(OUT, "thumbs")
WORKERS = 8
MAX_PAGES = int(sys.argv[1]) if len(sys.argv) > 1 else 240


def norm(t):
    return re.sub(r"[^a-z0-9]+", "", str(t).lower())


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def get_json(url):
    return json.loads(get(url).decode("utf-8", "replace"))


def harvest():
    """norm(title) -> image file name, newest pages first."""
    m = {}
    for page in range(1, MAX_PAGES + 1):
        try:
            d = get_json("%s/api/posts?page=%d&limit=100&order=desc" % (BASE, page))
        except Exception as e:
            print("  page %d failed: %s" % (page, e))
            break
        posts = d.get("posts") or []
        if not posts:
            break
        for p in posts:
            img = p.get("imageSm") or p.get("image")
            if not img:
                continue
            for key in (p.get("name"), p.get("title")):
                k = norm(key or "")
                if k and k not in m:
                    m[k] = img
        if page % 40 == 0:
            print("  harvested %d posts (%d titles)" % (page * 100, len(m)))
    return m


def download(img, dest):
    if os.path.exists(dest) and os.path.getsize(dest) > 2000:
        return True
    try:
        raw = get("%s/uploads/%s" % (BASE, urllib.parse.quote(img)), timeout=40)
        from PIL import Image
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.thumbnail((240, 360))
        im.save(dest, "JPEG", quality=78, optimize=True)
        return True
    except Exception:
        return False


def main():
    src = os.path.join(OUT, "circle-folders.json")
    if not os.path.exists(src):
        print("circle-folders.json missing - run circle_folders.py first")
        return 2
    data = json.load(open(src, encoding="utf-8"))
    os.makedirs(THUMBS, exist_ok=True)

    pmap_path = os.path.join(OUT, "posters.json")
    pmap = {}
    if os.path.exists(pmap_path):
        try:
            pmap = json.load(open(pmap_path, encoding="utf-8"))
        except Exception:
            pmap = {}

    need = {}
    for f in data["folders"]:
        for it in f["items"]:
            if not it[5]:
                k = norm(it[0])
                if k:
                    need.setdefault(k, it[0])
    print("folders: %d · titles: %d · missing posters: %d"
          % (len(data["folders"]), data["count"], len(need)))
    if not need:
        print("nothing to do")
        return 0

    index = harvest()
    hits = [(k, index[k]) for k in need if k in index]
    print("matched %d of %d missing posters" % (len(hits), len(need)))

    def job(kv):
        k, img = kv
        dest = os.path.join(THUMBS, "p-" + hashlib.sha1(k.encode("utf-8")).hexdigest()[:16] + ".jpg")
        return k, ("thumbs/" + os.path.basename(dest)) if download(img, dest) else None

    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for k, th in ex.map(job, hits):
            if th:
                pmap[k] = th
                done += 1
    print("downloaded %d posters" % done)

    filled = 0
    for f in data["folders"]:
        for it in f["items"]:
            if not it[5]:
                th = pmap.get(norm(it[0]))
                if th:
                    it[5] = th
                    filled += 1
    with open(src, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
        fh.write("\n")
    with open(pmap_path, "w", encoding="utf-8") as fh:
        json.dump(pmap, fh, ensure_ascii=False, separators=(",", ":"))
        fh.write("\n")
    print("filled %d poster slots · map size %d" % (filled, len(pmap)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
