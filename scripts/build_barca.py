#!/usr/bin/env python3
"""برشلونة الحية: ESPN إلى data/barca.json — كل 15 دقيقة، مجانًا في مستودع عام.

يأخذ البطاقة المحفوظة (الألقاب · القائمة · الهدافون · الترتيب) من state.html
ويستبدل بها المواعيد والنتائج والمباراة الجارية من ESPN، بنفس شكل BARCA_DATA
الذي تقرأه المنصة، بلا اختراع أي رقم.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATE = ROOT / "state.html"
OUT = ROOT / "data" / "barca.json"
sys.path.insert(0, str(HERE))

import barca_fixtures as B  # noqa: E402

SRC_NOTE = "ESPN — مواعيد برشلونة (لا ليغا · دوري أبطال أوروبا · كأس الملك) بتوقيت الرياض"


def _git(args, timeout=120):
    return subprocess.run(["git"] + args, cwd=str(ROOT), timeout=timeout,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def refresh_and_push_sports() -> None:
    """5.8.2: الرياضة كل 15 دقيقة مع برشلونة (نفس جدول barca.yml): جدول المباريات + أخبار الرياضة العربية.

    يُستدعى من داخل ورك فلو Barca Live فلا نحتاج لتعديل أي ملف workflow — السكربت نفسه
    يشغّل update_fixtures.py و update_sports.py ثم يرفع data/fixtures.json و data/sports.json.
    """
    for script, timeout in (("update_fixtures.py", 240), ("update_sports.py", 180)):
        try:
            r = subprocess.run([sys.executable, str(HERE / script)], cwd=str(ROOT), timeout=timeout)
            if r.returncode != 0:
                print("!! %s خرج بـ %d" % (script, r.returncode), file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            print("!! %s: %s" % (script, exc), file=sys.stderr)
    if "--no-push" in sys.argv or os.environ.get("SPORTS_SKIP_PUSH"):
        return
    tracked = ["data/fixtures.json", "data/sports.json"]
    existing = [f for f in tracked if (ROOT / f).exists()]
    if not existing:
        return
    _git(["add", "--"] + existing)
    if _git(["diff", "--cached", "--quiet"]).returncode == 0:
        print("sports: لا تغييرات — لا كوميت")
        return
    _git(["-c", "user.name=infinity-feeds-bot", "-c", "user.email=actions@users.noreply.github.com",
          "commit", "-m", "sports: تحديث المباريات وأخبار الرياضة من يلا كورة والمصادر العربية [skip ci]"])
    for i in range(1, 6):
        pr = _git(["pull", "--rebase", "--autostash", "-q", "origin", "main"], timeout=180)
        if pr.returncode == 0:
            ps = _git(["push", "origin", "main"], timeout=180)
            if ps.returncode == 0:
                print("sports: تم الرفع من المحاولة %d" % i)
                return
        else:
            conflicts = set(_git(["diff", "--name-only", "--diff-filter=U"]).stdout.split())
            if conflicts and conflicts <= set(tracked):
                _git(["checkout", "--theirs", "--"] + sorted(conflicts))
                _git(["add", "--"] + sorted(conflicts))
                _git(["-c", "user.name=infinity-feeds-bot", "-c", "user.email=actions@users.noreply.github.com",
                      "rebase", "--continue"], timeout=120)
                if _git(["push", "origin", "main"], timeout=180).returncode == 0:
                    print("sports: تم الرفع بعد حل التعارض (المحاولة %d)" % i)
                    return
        _git(["rebase", "--abort"])
        import time as _t
        _t.sleep(10)
    print("!! sports: فشل الرفع بعد 5 محاولات", file=sys.stderr)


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
    # 5.8.2: نفس إيقاع Barca Live (كل 15 دقيقة) يحدّث الرياضة أيضًا
    refresh_and_push_sports()
    return 0


if __name__ == "__main__":
    sys.exit(main())
