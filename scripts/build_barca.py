#!/usr/bin/env python3
"""برشلونة الحية: ESPN إلى data/barca.json — كل 15 دقيقة، مجانًا في مستودع عام.

يأخذ البطاقة المحفوظة (الألقاب · القائمة · الهدافون · الترتيب) من state.html
ويستبدل بها المواعيد والنتائج والمباراة الجارية من ESPN، بنفس شكل BARCA_DATA
الذي تقرأه المنصة، بلا اختراع أي رقم.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATE = ROOT / "state.html"
OUT = ROOT / "data" / "barca.json"
sys.path.insert(0, str(HERE))

import barca_fixtures as B  # noqa: E402

SRC_NOTE = "ESPN — مواعيد برشلونة (لا ليغا · دوري أبطال أوروبا · كأس الملك) بتوقيت الرياض"


def clean(rows, n=None):
    out = []
    for r in (rows if n is None else rows[-n:]):
        out.append({"iso": r["iso"], "d": r["d"], "c": r["c"], "m": r["m"], "t": r["t"],
                    "state": r["state"], "minute": r.get("minute", ""),
                    "hs": r.get("hs"), "as": r.get("as")})
    return out


def main() -> int:
    data = B.collect()
    html = STATE.read_text(encoding="utf-8") if STATE.exists() else ""
    bd = {}
    m = re.search(r"^const BARCA_DATA=(\{.*\});[ \t]*$", html, re.M)
    if m:
        try:
            bd = json.loads(m.group(1))
        except Exception:
            bd = {}
    if not bd:
        print("!! BARCA_DATA غير موجود في state.html — لا شيء يُكتب", file=sys.stderr)
        return 1

    write_state = "--state" in sys.argv
    if data.get("fixtures") or data.get("results"):
        bd["live"] = clean(data.get("live") or [])
        bd["fixtures"] = clean(data.get("fixtures") or [])
        bd["results"] = clean(data.get("results") or [], 5)
        bd["fixturesSrc"] = SRC_NOTE
        bd["fixturesAt"] = data["updated"]
        payload = json.dumps(bd, ensure_ascii=False, separators=(",", ":"))
        if m and write_state:
            html = html[:m.start()] + "const BARCA_DATA=" + payload + ";" + html[m.end():]
            STATE.write_text(html, encoding="utf-8")
        print(f"barca: {len(bd['fixtures'])} قادمة · {len(bd['live'])} حية · {len(bd['results'])} نتائج")
    else:
        print("!! ESPN لم يرجع شيئًا — نكتب البطاقة المحفوظة كما هي", file=sys.stderr)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    txt = json.dumps(bd, ensure_ascii=False, separators=(",", ":"))
    old = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
    OUT.write_text(txt, encoding="utf-8")
    print("barca.json: تغيّر" if old != txt else "barca.json: لا تغيير")
    return 0


if __name__ == "__main__":
    sys.exit(main())
