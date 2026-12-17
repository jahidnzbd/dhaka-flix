#!/usr/bin/env python3
"""Build the Live TV shelf for Dhaka Flix from the BAS Network live page.

Source page  : http://movie.basnetbd.com/            (channel list + categories)
Stream form  : http://10.20.30.40:8088/<id>/index.m3u8   (HLS, no token needed)
Outputs      : docs/live.json  (for the TV app)
               docs/live.m3u   (IPTV playlist for OTT Navigator)
               docs/logos/*    (mirrored channel logos - the app is https, logos are http)

Run:  python live.py
"""
import io
import json
import os
import re
import sys
import urllib.request
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding="utf-8")

PAGE = "http://movie.basnetbd.com/"
STREAM = "http://10.20.30.40:8088/{id}/index.m3u8"
PLAY = "http://movie.basnetbd.com/img/play.php?stream={id}"
LOGO = "http://movie.basnetbd.com/assets/images/{img}"
UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs")

# channel id -> display name (ids come from the site's own channel list)
NAMES = {
    101: ("Live 101", "Sports"),
    102: ("T Sports", "Sports"),
    106: ("GTV", "Sports"),
    110: ("Star Sports 1", "Sports"),
    115: ("Star Sports 2", "Sports"),
    119: ("Sony Ten 1", "Sports"),
    120: ("Sony Ten 2", "Sports"),
    121: ("Sony Ten 3", "Sports"),
    123: ("Star Sports Select 1", "Sports"),
    124: ("Star Sports Select 2", "Sports"),
    127: ("A Sports", "Sports"),
    128: ("PTV Sports", "Sports"),
    201: ("Independent TV", "Bangla"),
    202: ("ATN Bangla", "Bangla"),
    203: ("ATN News", "Bangla"),
    204: ("DBC News", "Bangla"),
    205: ("Somoy TV", "Bangla"),
    206: ("Maasranga TV", "Bangla"),
    207: ("Channel i", "Bangla"),
    209: ("Jamuna TV", "Bangla"),
    301: ("Zee Bangla", "Bangla"),
    302: ("Star Jalsha", "Bangla"),
    303: ("Jalsha Movies", "Bangla"),
    304: ("Colors Bangla", "Bangla"),
    306: ("Sony Aath", "Bangla"),
    401: ("Star Plus", "Hindi"),
    402: ("Star Gold", "Hindi"),
    403: ("Sony Entertainment", "Hindi"),
    405: ("Colors TV", "Hindi"),
    406: ("Zee Cinema", "Hindi"),
    407: ("Sony Max HD", "Hindi"),
    501: ("Star Movies", "English"),
    503: ("Sony Pix", "English"),
    801: ("Discovery", "English"),
    802: ("National Geographic", "English"),
    601: ("Nick", "Others"),
    602: ("Hungama", "Others"),
    703: ("Masti", "Others"),
    704: ("Sangeet Bangla", "Others"),
}

ROW_RE = re.compile(
    r'<li class="([^"]+)"[^>]*>\s*<a[^>]*onclick="view\.location\.href=\'img/play\.php\?stream=(\d+)\'"[^>]*>'
    r'\s*<img src="assets/images/([^"]+)"',
    re.I | re.S,
)


def get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), dict(r.headers)


def channel_list():
    raw, _ = get(PAGE)
    html = raw.decode("utf-8", "replace")
    out = []
    for cat, cid, img in ROW_RE.findall(html):
        cid = int(cid)
        name, mapped_cat = NAMES.get(cid, (None, None))
        if not name:
            name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", os.path.splitext(img)[0])
            name = re.sub(r"\d{6,}$", "", name).replace("-", " ").strip().title()
        out.append({"id": cid, "name": name, "cat": mapped_cat or cat.strip().title(), "img": img})
    # one entry per id, keep first
    seen, uniq = set(), []
    for c in out:
        if c["id"] in seen:
            continue
        seen.add(c["id"])
        uniq.append(c)
    return uniq


def check(ch):
    try:
        raw, hdr = get(STREAM.format(id=ch["id"]), timeout=8)
        ok = raw[:7] == b"#EXTM3U"
        return ok, hdr.get("Content-Type", "")
    except Exception:
        return False, ""


def mirror_logo(ch):
    """Download the channel logo and keep a small copy inside docs/logos."""
    name = "%d-%s" % (ch["id"], re.sub(r"[^a-z0-9]+", "-", ch["name"].lower()).strip("-"))
    ext = os.path.splitext(ch["img"])[1].lower() or ".png"
    fn = name + (".png" if ext == ".png" else ".jpg")
    path = os.path.join(OUT, "logos", fn)
    if os.path.exists(path):
        return "logos/" + fn
    try:
        raw, _ = get(LOGO.format(img=quote(ch["img"], safe="")), timeout=20)
        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA")
        im.thumbnail((200, 200), Image.LANCZOS)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if fn.endswith(".png"):
            im.save(path, "PNG", optimize=True)
        else:
            im.convert("RGB").save(path, "JPEG", quality=85, optimize=True)
        return "logos/" + fn
    except Exception:
        return ""


def main():
    os.makedirs(OUT, exist_ok=True)
    chans = channel_list()
    print("channels listed: %d" % len(chans), flush=True)

    with ThreadPoolExecutor(max_workers=12) as pool:
        checks = list(pool.map(lambda c: (c, check(c)), chans))
        live = [c for c, (ok, ct) in checks if ok]
        print("streams alive: %d" % len(live), flush=True)
        logos = dict(zip([c["id"] for c in live],
                         pool.map(mirror_logo, live)))

    rows = []
    for c in sorted(live, key=lambda x: (x["cat"], x["id"])):
        rows.append([c["name"], c["cat"], c["id"],
                     STREAM.format(id=c["id"]),
                     PLAY.format(id=c["id"]),
                     logos.get(c["id"], "")])

    payload = {
        "generatedAt": __import__("datetime").datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "count": len(rows),
        "channels": rows,
    }
    with open(os.path.join(OUT, "live.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")

    lines = ["#EXTM3U", '# Dhaka Flix - Live TV (BAS Network, BDIX)']
    for name, cat, cid, url, _play, logo in rows:
        logo_url = ("https://jahidnzbd.github.io/dhaka-flix/" + logo) if logo else ""
        attr = ' tvg-id="%d" group-title="%s"' % (cid, cat)
        if logo_url:
            attr += ' tvg-logo="%s"' % logo_url
        lines.append("#EXTINF:-1%s,%s" % (attr, name))
        lines.append(url)
    with open(os.path.join(OUT, "live.m3u"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")

    print("wrote live.json (%d channels) and live.m3u" % len(rows))
    dead = [c["id"] for c, (ok, _) in checks if not ok]
    if dead:
        print("offline ids: %s" % dead)
    return 0


if __name__ == "__main__":
    sys.exit(main())
