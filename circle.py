#!/usr/bin/env python3
"""Circle FTP (BDIX) folder shortcuts for the Dhaka Flix TV app.

The site's own API publishes its "direct link" tree:
    GET http://new.circleftp.net:5000/api/index-links

That tree is what the app shows as a row of folder cards. Every link is a plain
HTTP directory listing on http://ftpN.circleftp.net/FILE/... , so the TV browser
can open it as it is.

Run:  python circle.py
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

sys.stdout.reconfigure(encoding="utf-8")

API = "http://new.circleftp.net:5000/api/index-links"
UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs")


def get_json(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def main():
    data = get_json(API)
    sections = data.get("indexLinks") or []
    rows, seen = [], set()
    for sec in sections:
        sname = (sec.get("name") or "").strip()
        for child in (sec.get("children") or []):
            link = (child.get("link") or "").strip()
            name = (child.get("name") or "").strip()
            if not link or link == "#" or not name or link in seen:
                continue
            seen.add(link)
            rows.append([name, link, sname])
        link = (sec.get("link") or "").strip()
        name = sname
        if link and link != "#" and name and link not in seen:
            seen.add(link)
            rows.append([name, link, sname])

    payload = {
        "generatedAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "count": len(rows),
        "items": rows,
    }
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "circle.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print("wrote circle.json (%d folders)" % len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
