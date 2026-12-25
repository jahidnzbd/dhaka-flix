#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Public M3U playlists -> one category row each in the TV app.

The list owners refresh their playlists themselves, so this only mirrors the
current channel set into docs/lists.json. Run hourly (update.ps1).
"""
import json
import os
import concurrent.futures
import re
import socket
import sys
import time
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

OUT = "docs/lists.json"
UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"

# (display name, url)  -- the display name is the row heading on the TV
SOURCES = [
    ("Toffee Live", "https://raw.githubusercontent.com/srhady/toffee-bd/refs/heads/main/toffee_playlist.m3u"),
    ("Willow Cricket", "https://raw.githubusercontent.com/srhady/willow-event/refs/heads/main/live_sports.m3u"),
    ("Prime Video Sports", "https://raw.githubusercontent.com/srhady/willow-event/refs/heads/main/primevideo_sports.m3u"),
    ("SonyLIV", "https://raw.githubusercontent.com/srhady/SonyLiv/refs/heads/main/sonyliv_playlist.m3u"),
    ("Crichd Live Event", "https://raw.githubusercontent.com/srhady/crichd-speical-live-event/refs/heads/main/playlist.m3u"),
    ("BDxTV", "https://raw.githubusercontent.com/abusaeeidx/BDxTV/refs/heads/main/playlist_s.m3u"),
    ("Toffee (auto)", "https://raw.githubusercontent.com/sm-monirulislam/Toffee-Auto-Update/refs/heads/main/toffee_playlist.m3u"),
    ("Live Sports Data", "https://raw.githubusercontent.com/sm-monirulislam/Upcoming-and-Live-Sports-Data/refs/heads/main/Sports_data.m3u"),
    ("Tapmad", "https://raw.githubusercontent.com/sm-monirulislam/Tapmad_Auto_Update_Playlist/refs/heads/main/tapmad_sm.m3u"),
    ("SonyLIV Events", "https://raw.githubusercontent.com/sm-monirulislam/SonyLiv_Event_Playlist/refs/heads/main/sonyLiv.m3u"),
    ("AynaOTT", "https://raw.githubusercontent.com/sm-monirulislam/AynaOTT_Auto_Update_Playlist/refs/heads/main/aynaott.m3u"),
    ("Jago BD", "https://raw.githubusercontent.com/sm-monirulislam/jago_bd_auto_update_playlist-/refs/heads/main/jago_bd_main.m3u"),
]

ATTR = re.compile(r'([a-zA-Z0-9_-]+)="([^"]*)"')
COUNTRIES = {"BD", "IN", "PK", "US", "UK", "GB", "AE", "SA", "NP", "BT", "LK", "MY", "SG"}


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8", "replace")


def is_stream(u):
    if not u:
        return False
    ul = u.lower()
    if ul.startswith("acestream://") or ul.startswith("rtmp://"):
        return False
    return ul.startswith("http://") or ul.startswith("https://")


def parse(text):
    """#EXTINF:<dur> attrs,Name  followed by optional #KODIPROP/#EXTVLCOPT and the URL."""
    items, seen = [], set()
    name, logo, group = None, "", ""
    props = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.upper().startswith("#EXTINF"):
            # the title starts after the LAST quoted attribute, not after the
            # first comma - artwork URLs like "…w_300,q_85/…" contain commas
            q = line.rfind('"')
            cut = line.find(",", q + 1) if q >= 0 else line.find(",")
            if cut < 0:
                cut = line.find(",")
            head, title = line[:cut], line[cut + 1:]
            attrs = dict(ATTR.findall(head))
            name = title.strip() or attrs.get("tvg-name", "").strip()
            logo = attrs.get("tvg-logo", "").strip()
            group = attrs.get("group-title", "").strip()
            props = []
            continue
        if line.startswith("#KODIPROP") or line.startswith("#EXTVLCOPT"):
            props.append(line)          # ClearKey / user-agent hints, keep verbatim
            continue
        if line.startswith("#"):
            continue
        if name is not None and is_stream(line):
            url = line.split("|")[0].strip() if "|" in line.split("?")[0] else line
            if url not in seen:
                seen.add(url)
                items.append([name or "Live", group, "", url, logo, 0, list(props)])
        name, logo, group, props = None, "", "", []
    return items


def write_m3u(lists, path="docs/lists.m3u", prefix=""):
    """One combined playlist: group-title = the source list, so Kodi shows tabs."""
    lines = ["#EXTM3U", "# Dhaka Flix - public playlists (Toffee, Willow, SonyLIV, AynaOTT ...)"]
    for L in lists:
        for it in L["items"]:
            title, group, _q, url, logo = it[0], it[1], it[2], it[3], it[4]
            # one group per list: the remote should not have to scroll 80 groups
            g = (prefix + L["name"]).replace('"', "'")
            lg = (' tvg-logo="%s"' % logo.replace('"', "'")) if logo else ""
            lines.append('#EXTINF:-1 group-title="%s"%s,%s' % (g, lg, title.replace(",", " ")))
            for prop in (it[6] if len(it) > 6 else []):
                lines.append(prop)
            lines.append(url)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return path


def write_kodi(live_path="docs/live.m3u", lists_path="docs/lists.m3u",
               out="docs/kodi.m3u"):
    """IPTV Simple Client takes one M3U: BDIX live TV + the public playlists."""
    body = []
    for src in (live_path, lists_path):
        if not os.path.exists(src):
            continue
        with open(src, encoding="utf-8") as f:
            for line in f.read().splitlines():
                if not line.strip() or line.startswith("#EXTM3U"):
                    continue
                if src == live_path:
                    # 1 = the BDIX channels, so they stay on top of Kodi's group list
                    line = re.sub(r'group-title="(?!1 )', 'group-title="1 ', line)
                body.append(line)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write("#EXTM3U\n")
        f.write("# Dhaka Flix - Kodi / IPTV Simple Client (live TV + public playlists)\n")
        f.write("\n".join(body) + "\n")
    return out


HEALTH_WORKERS = 32
HEALTH_TIMEOUT = 6


def _alive(url):
    """True when the server answers with playable bytes (HLS needs an #EXTM3U body)."""
    import urllib.error

    def open_url(method, rng):
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Accept": "*/*",
            "Range": rng,
        }, method=method)
        return urllib.request.urlopen(req, timeout=HEALTH_TIMEOUT)

    try:
        r = open_url("GET", "bytes=0-4095")
    except urllib.error.HTTPError as e:
        # 403/404/410 = gone. 405 = HEAD-only server, fall through to the retry below.
        if e.code in (403, 404, 410, 451):
            return False
        try:
            r = open_url("GET", "bytes=0-1023")
        except Exception:
            return False
    except Exception:
        return False

    try:
        if getattr(r, "status", 200) not in (200, 206):
            return False
        body = r.read(4096)
        ctype = (r.headers.get("Content-Type") or "").lower()
        if not body:
            return False
        low = body[:64].lstrip().lower()
        if low.startswith(b"#extm3u"):
            return True
        if b"<html" in body[:512].lower() or low.startswith(b"<!doctype"):
            return False          # an error page, not media
        if "mpegurl" in ctype or "video" in ctype or "octet-stream" in ctype:
            return True
        return len(body) > 0
    except Exception:
        return False
    finally:
        try:
            r.close()
        except Exception:
            pass


def drop_dead(lists, label=""):
    """Filter every list in place; returns (kept, dropped) counts.

    DFX_SKIP_HEALTH=1 turns the check off - the GitHub Actions runner is outside
    BDIX, so almost every stream looks dead there and would be dropped.
    A list that loses nearly everything is kept as fetched for the same reason:
    the checker could not reach it, the channels did not die.
    """
    jobs = [(li, ii, it[3]) for li, L in enumerate(lists) for ii, it in enumerate(L["items"])]
    if not jobs:
        return lists, 0, 0
    total = len(jobs)
    if os.environ.get("DFX_SKIP_HEALTH") == "1":
        print(f"  health{(' ' + label) if label else ''}: skipped (DFX_SKIP_HEALTH=1) - {total} kept as fetched")
        return lists, total, 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=HEALTH_WORKERS) as ex:
        ok = list(ex.map(lambda j: _alive(j[2]), jobs))
    for L in lists:
        L["_new"] = []
    for (li, ii, url), good in zip(jobs, ok):
        if good:
            lists[li]["_new"].append(lists[li]["items"][ii])
    for L in lists:
        before, alive = len(L["items"]), len(L["_new"])
        if before >= 4 and alive < before * 0.25:
            print(f"  health: {L['name']}: only {alive}/{before} answered - keeping the list as fetched")
            L["items"] = list(L["items"])
        else:
            L["items"] = L["_new"]
        L.pop("_new", None)
    lists = [L for L in lists if L["items"]]
    kept = sum(len(L["items"]) for L in lists)
    dropped = total - kept
    print(f"  health{(' ' + label) if label else ''}: {kept} live / {dropped} dropped")
    return lists, kept, dropped


MOV_CAP = 60          # newest titles per category kept in the Kodi playlist
SITE = "https://jahidnzbd.github.io/dhaka-flix/"


def movie_entries(cap=MOV_CAP):
    """[title, group, '', url, logo, 0, []] rows from movies.json, newest first."""
    del entries[:]                 # fresh every call - the list is module level
    path = os.path.join("docs", "movies.json")
    if not os.path.exists(path):
        return []
    try:
        d = json.load(open(path, encoding="utf-8"))
    except Exception:
        return []
    rows = d.get("movies") or []
    per, seen = {}, {}
    for r in rows:
        try:
            title, cat, url, th = r[0], r[3], r[4], (r[11] if len(r) > 11 else "")
        except Exception:
            continue
        if not url:
            continue
        per.setdefault(cat, 0)
        if per[cat] >= cap:
            continue
        per[cat] += 1
        logo = (SITE + th) if th else ""
        key = (title or "").lower()
        if key in seen:
            continue
        seen[key] = 1
        group = "Movie - " + str(cat)
        year = r[1] if len(r) > 1 else ""
        ts = r[7] if len(r) > 7 else 0
        name = str(title) + (" (" + str(year) + ")" if year else "")
        entries.append([name, group, "", url, logo, 0, [], ts or 0])

    # movies.json is already newest-first (scan.py) and hand-added titles from
    # docs/extras.json sit in front of it, so the file order is kept as it is:
    # that is what keeps a pinned title at 001 even after newer uploads arrive.
    for i, e in enumerate(entries):
        e[0] = "%03d %s" % (i + 1, e[0])
        del e[7]
    return entries


def previous_lists(path=OUT):
    """name -> last good list, so a source that fails to fetch this hour keeps
    its channels instead of vanishing from lists.json / lists.m3u."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:  # noqa: BLE001
        return {}
    return {L.get("name"): L for L in d.get("lists", [])
            if L.get("name") and L.get("items")}


entries = []


def main():
    lists, total = [], 0
    prev = previous_lists()
    for title, url in SOURCES:
        try:
            items = parse(fetch(url))
        except Exception as e:
            print(f"  ! {title}: {e}")
            items = []
        if not items:
            old = prev.get(title)
            if old and old.get("items"):
                lists.append({"name": title, "src": url, "count": len(old["items"]),
                              "items": old["items"]})
                total += len(old["items"])
                print(f"  ~ {title}: fetch failed, kept previous {len(old['items'])}")
            else:
                print(f"  - {title}: 0 (no previous copy)")
            continue
        lists.append({"name": title, "src": url, "count": len(items), "items": items})
        total += len(items)
        print(f"  + {title}: {len(items)}")

    # never wipe a working catalogue because every source failed at once
    if not lists:
        print("no list fetched - previous lists.json kept")
        return 1

    # only keep channels that actually answer right now
    lists, kept, dropped = drop_dead(lists)
    total = sum(len(L["items"]) for L in lists)

    data = {"generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "count": total, "lists": lists}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"wrote {OUT}: {len(lists)} lists, {total} channels, "
          f"{os.path.getsize(OUT) // 1024} KB")
    # Kodi / OTT Navigator cannot read lists.json, they want a playlist file
    m3u = write_m3u(lists, prefix="2 ")
    print(f"wrote {m3u} ({os.path.getsize(m3u) // 1024} KB)")
    # a small playlist that holds nothing but the newest uploads, so "what is new"
    # is one tap away on any player (OTT Navigator / Kodi / VLC)
    newest = movie_entries()[:60]
    if newest:
        write_m3u([{"name": "New Movies",
                    "items": [[e[0], "", "", e[3], e[4], 0, []] for e in newest]}],
                  "docs/new.m3u")
        print("wrote docs/new.m3u (" + str(len(newest)) + " newest movies)")
    kodi = write_kodi()
    print(f"wrote {kodi} ({os.path.getsize(kodi) // 1024} KB)")
    # newest movies joined into the same Kodi playlist (group-title = category)
    movs = movie_entries()
    if movs:
        by_cat = {}
        for it in movs:
            cat = it[1].replace("Movie - ", "")
            by_cat.setdefault(cat, []).append([it[0], "", "", it[3], it[4], 0, []])
        merged = [{"name": "Movie - " + k, "items": v} for k, v in by_cat.items()]
        write_m3u(merged, "docs/_movies_tmp.m3u", prefix="9 ")
        with open("docs/kodi.m3u", "a", encoding="utf-8") as f:
            for line in open("docs/_movies_tmp.m3u", encoding="utf-8").read().splitlines():
                if line.strip() and not line.startswith("#EXTM3U"):
                    f.write(line + "\n")
        os.remove("docs/_movies_tmp.m3u")
        print(f"kodi.m3u: + {len(movs)} newest movies ({len(set(m[1] for m in movs))} groups)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
