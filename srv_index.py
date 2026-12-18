# -*- coding: utf-8 -*-
"""Rebuild docs/srv/index.json from the per-server payloads already on disk."""
import glob, json, os, time

HERE = os.path.dirname(os.path.abspath(__file__))
SRV = os.path.join(HERE, "docs", "srv")
ORDER = ["flx7", "flx8", "flx10", "flx12", "ftp1", "ftp2", "ftp3", "ftp4", "ftp5",
         "ftp7", "disc1", "disc2", "amad", "ctgm", "n48"]

out = []
for path in glob.glob(os.path.join(SRV, "*.json")):
    base = os.path.basename(path)[:-5]
    if base == "index":
        continue
    try:
        d = json.load(open(path, encoding="utf-8"))
    except Exception:
        continue
    if not d.get("movies") or (d.get("count") or 0) < 20:
        continue
    out.append({"id": base, "name": d.get("name", base), "count": d.get("count", 0),
                "categories": [c["name"] for c in d.get("categories", [])]})

out.sort(key=lambda s: (ORDER.index(s["id"]) if s["id"] in ORDER else 99, -s["count"]))
with open(os.path.join(SRV, "index.json"), "w", encoding="utf-8") as f:
    json.dump({"generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"), "servers": out},
              f, ensure_ascii=False, indent=1)
print(f"{len(out)} servers: " + ", ".join(f'{s["name"]}={s["count"]}' for s in out))
