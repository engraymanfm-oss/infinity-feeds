#!/usr/bin/env python3
"""يصدّر من state.html الملف الذي تقرأه المنصة:

    data/news.json    {"at":..., "curated":{...}, "snapshot":{...}}

data/barca.json لا يُكتب هنا: يتولاه workflow «Barca Live» كل 15 دقيقة من ESPN،
والمنصة تقرأ الأخبار الحية من /api/live-sport. كتابته من دورة الأخبار كانت تجعله
يتعارض مع كوميت Barca Live (CONFLICT in data/barca.json) فتفشل تشغيلات News Feeds.

لا يلمس الشبكة ولا يغيّر شيئًا: قراءة وتحويل فقط. exit 0 دائمًا إلا لو state.html تالف.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state.html"
OUT = ROOT / "data"


def block(name: str):
    html = STATE.read_text(encoding="utf-8")
    m = re.search(r"^const " + name + r"=(.+);[ \t]*$", html, re.M)
    if not m:
        raise SystemExit(f"!! const {name} block not found in state.html")
    return json.loads(m.group(1))


def write(name: str, data) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / name
    txt = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    old = p.read_text(encoding="utf-8") if p.exists() else ""
    p.write_text(txt, encoding="utf-8")
    return 0 if old == txt else 1


def main() -> int:
    changed = 0
    curated = block("CURATED")
    snapshot = block("SNAPSHOT")
    at = block("CURATED_AT") if False else None
    m = re.search(r"^const CURATED_AT=\"([^\"]*)\";[ \t]*$",
                  STATE.read_text(encoding="utf-8"), re.M)
    at = m.group(1) if m else ""
    changed += write("news.json", {"at": at, "curated": curated})
    changed += write("news-snapshot.json", {"at": at, "snapshot": snapshot})
    # barca.json ملك Barca Live — لا نكتبه هنا حتى لا يتعارض الرفعان.
    total = sum(len(v or []) for v in curated.values())
    print(f"export: news {len(curated)} keys / {total} items · changed={changed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
