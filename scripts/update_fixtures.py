# -*- coding: utf-8 -*-
"""جدول المباريات لـ infinity-feeds — من ESPN + يلا كورة.

نسخة المستودع العام: بلا واجهة ولا صفحة، تكتب ملف بيانات واحد يقرأه أي عميل:

    data/fixtures.json = {"fixtures": {...}, "yalla": {...}}

بنفس شكل `data/fixtures.json` في infinity-platform، حرفًا بحرف:
* `fixtures` — القادمة والمباشرة (ESPN + يلا كورة) + النتائج السابقة (آخر 7 أيام) + شعارات الأندية.
  المفتاح `FIXTURES18` في صفحة المنصة يساوي هذا الكائن كما هو.
* `yalla` — مباريات اليوم من مركز مباريات يلا كورة بالعربي (حالة، نتيجة، توقيت، شعارات، رابط).
  المفتاح `YALLA` في صفحة المنصة يساوي هذا الكائن كما هو.

يُستدعى من `build_barca.py` (ورك فلو Barca Live) كل 15 دقيقة، ولا تشغّله دورة الأخبار (5.9.9) ويمكن تشغيله منفردًا:

    python3 scripts/update_fixtures.py            # يكتب data/fixtures.json
    python3 scripts/update_fixtures.py --dry      # يعرض ما سيكتبه فقط

المبدأ: كل رقم من المصدر نفسه؛ وما لا يوجد يُترك فارغًا ولا يُخترع.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "fixtures.json"

RIYADH = timezone(timedelta(hours=3))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")

LEAGUES = [
    ("esp.1", "الدوري الإسباني"),
    ("eng.1", "الدوري الإنجليزي"),
    ("ksa.1", "الدوري السعودي (روشن)"),
]
DAYS_BACK = 7
DAYS_AHEAD = 4
YALLA_SRC = "https://www.yallakora.com/matches-center"


def fetch(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ar,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def espn_day(league: str, day: datetime) -> list:
    url = ("https://site.api.espn.com/apis/site/v2/sports/soccer/%s/scoreboard?dates=%s"
           % (league, day.strftime("%Y%m%d")))
    try:
        d = json.loads(fetch(url))
    except Exception as exc:                                    # noqa: BLE001
        print("  !! ESPN %s %s: %s" % (league, day.strftime("%Y%m%d"), exc), file=sys.stderr)
        return []
    out = []
    for e in d.get("events") or []:
        comp = (e.get("competitions") or [{}])[0]
        cs = comp.get("competitors") or []
        if len(cs) < 2:
            continue
        home = next((c for c in cs if c.get("homeAway") == "home"), cs[0])
        away = next((c for c in cs if c.get("homeAway") == "away"), cs[1])
        st = (comp.get("status") or {}).get("type") or {}
        out.append({
            "date": e.get("date"),
            "home": (home.get("team") or {}).get("displayName") or "",
            "away": (away.get("team") or {}).get("displayName") or "",
            "homeLogo": (home.get("team") or {}).get("logo") or "",
            "awayLogo": (away.get("team") or {}).get("logo") or "",
            "hs": home.get("score"),
            "as": away.get("score"),
            "completed": bool(st.get("completed")),
            "state": st.get("state") or "pre",
            "clock": (comp.get("status") or {}).get("displayClock") or "",
        })
    return out


def espn_all() -> dict:
    today = datetime.now(RIYADH).replace(hour=0, minute=0, second=0, microsecond=0)
    days = [today + timedelta(days=n) for n in range(-DAYS_BACK, DAYS_AHEAD + 1)]
    leagues, logos = [], {}
    for lid, label in LEAGUES:
        rows = []
        for day in days:
            for m in espn_day(lid, day):
                rows.append(m)
                if m["homeLogo"]:
                    logos[m["home"]] = m["homeLogo"]
                if m["awayLogo"]:
                    logos[m["away"]] = m["awayLogo"]
            time.sleep(0.15)
        rows.sort(key=lambda x: x["date"] or "")
        leagues.append({"id": lid, "label": label, "rows": rows})
        print("  · ESPN %-6s %d مباراة" % (lid, len(rows)))
    return {"leagues": leagues, "logos": logos}


MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
             "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]


def dt_of(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(RIYADH)


def span_label(acc: list) -> str:
    if not acc:
        return ""
    days = sorted({d.day for d in acc})
    month = acc[0].month
    if len(days) == 1:
        return "%d %s" % (days[0], MONTHS_AR[month - 1])
    return "%d–%d %s" % (days[0], days[-1], MONTHS_AR[month - 1])


def build_fixtures(espn: dict) -> dict:
    now = datetime.now(RIYADH)
    leagues, results = [], []
    for lg in espn["leagues"]:
        up, done = [], []
        for r in lg["rows"]:
            if not r.get("date"):
                continue
            dt = dt_of(r["date"])
            live = r["state"] == "in"
            row = [dt.strftime("%Y-%m-%dT%H:%M"), r["home"], r["away"]]
            if live or r["completed"]:
                try:
                    row += [int(r["hs"]), int(r["as"])]
                except (TypeError, ValueError):
                    row += [None, None]
                if live:
                    row.append("مباشر" + ((" · " + r["clock"]) if r.get("clock") else ""))
            if r["completed"]:
                done.append(row)
            elif live or dt >= now - timedelta(hours=3):
                up.append(row)
        if up:
            up_dates = [datetime.strptime(r[0], "%Y-%m-%dT%H:%M") for r in up]
            leagues.append({"n": lg["label"], "round": span_label(up_dates), "fx": up[:14]})
        if done:
            res_dates = [datetime.strptime(r[0], "%Y-%m-%dT%H:%M") for r in done]
            results.append({"n": lg["label"], "round": span_label(res_dates) or "آخر 7 أيام",
                            "fx": done[::-1][:14]})
    return {
        "updated": now.strftime("%d/%m %H:%M") + " بتوقيت الرياض",
        "src": "ESPN + يلا كورة (" + YALLA_SRC + ")",
        "leagues": leagues,
        "results": results,
        "logos": espn["logos"],
        "note": "المصادر: ESPN للقادمة والمباشرة والنتائج، ويلا كورة لمركز المباريات بالعربي. المواعيد بتوقيت الرياض.",
    }


# ───────────────────────────── يلا كورة
def _url_end(s, open_paren):
    """نهاية رابط داخل markdown: أول ) يتبعها فراغ — الروابط فيها أقواس مثل (1)."""
    i = open_paren + 1
    while True:
        j = s.find(")", i)
        if j < 0:
            return -1
        if s[j + 1:j + 2] in ("", " "):
            return j
        i = j + 1


def _img_split(line):
    """يرجع (pre, img1, img2, middle, tail) من سطر مباراة في يلا كورة."""
    k1 = line.find("![Image ")
    if k1 < 0:
        return None
    a1 = line.find("](", k1)
    e1 = _url_end(line, a1 + 1)
    k2 = line.find("![Image ", e1)
    if k2 < 0:
        return None
    a2 = line.find("](", k2)
    e2 = _url_end(line, a2 + 1)
    if min(a1, e1, a2, e2) < 0:
        return None
    url1 = line[a1 + 2:e1].strip()
    url2 = line[a2 + 2:e2].strip()
    middle = line[e1 + 1:k2].strip()
    tail = line[e2 + 1:].strip()
    return line[:k1], url1, url2, middle, tail


def _parse_middle(mid):
    """يفصل «المستضيف · النتيجة · الوقت» حتى لو التصق «---» بالوقت."""
    mid = mid.strip()
    k = mid.rfind(":")
    if k < 2:
        return "", "", ""
    tm = mid[k - 2:k + 3].strip()
    rest = mid[:k - 2].strip()
    if rest.endswith("---"):
        return rest[:-3].strip(), "---", tm
    j = rest.rfind(" ")
    cand = rest[j + 1:] if j >= 0 else ""
    if cand and "-" in cand and cand.replace("-", "").isdigit():
        return rest[:j].strip(), cand, tm
    return rest, "", tm


def _riyadh_time(tm: str) -> str:
    """يلا كورة يعرض التوقيت بتوقيت مصر (UTC+2 شتاءً)؛ الرياض UTC+3.

    تحقّق 2026-12-02: كل مباريات اليوم متطابقة مع ESPN بفارق 60 دقيقة بالضبط.
    """
    m = re.match(r"^(\d{1,2}):(\d{2})$", (tm or "").strip())
    if not m:
        return tm
    h = (int(m.group(1)) + 1) % 24
    return "%02d:%s" % (h, m.group(2))


def build_yalla() -> dict:
    try:
        md = fetch("https://r.jina.ai/" + YALLA_SRC, timeout=70).decode("utf-8", "replace")
    except Exception as exc:                                    # noqa: BLE001
        print("  !! يلا كورة: %s" % exc, file=sys.stderr)
        return {"updated": "", "src": YALLA_SRC, "leagues": []}
    leagues = []
    cur = {"n": "مباريات اليوم", "matches": []}
    for raw in md.splitlines():
        line = raw.strip()
        if not line.startswith("[") or "![Image" not in line:
            continue
        if "##" in line:
            head = line[line.find("##") + 2:]
            name = head.split("](")[0].strip()
            if name:
                if cur["matches"]:
                    leagues.append(cur)
                cur = {"n": name, "matches": []}
            continue
        if line.count("![Image") < 2:
            continue
        parts = _img_split(line)
        if not parts:
            continue
        pre, url1, url2, middle, tail = parts
        home, score, tm = _parse_middle(middle)
        if not home or not tm:
            continue
        away = tail.split("](")[0].strip().lstrip("[").strip()
        match_url = ""
        if "](" in tail:
            match_url = tail.rsplit("](", 1)[-1].split(" ")[0].rstrip(")")
        pre_txt = " ".join(pre.lstrip("[").split())
        status = ("finished" if "انتهت" in pre_txt else
                  "live" if ("مباشر" in pre_txt or "الشوط" in pre_txt or "دقيقة" in pre_txt) else
                  "soon")
        cur["matches"].append({
            "h": home, "a": away, "hi": url1, "ai": url2, "t": _riyadh_time(tm),
            "s": "" if score in ("", "---") else score,
            "st": status, "ch": pre_txt[:60], "u": match_url,
        })
    if cur["matches"]:
        leagues.append(cur)
    total = sum(len(l["matches"]) for l in leagues)
    print("  · يلا كورة %d مباراة في %d بطولة" % (total, len(leagues)))
    return {
        "updated": datetime.now(RIYADH).strftime("%d/%m %H:%M") + " بتوقيت الرياض",
        "src": YALLA_SRC,
        "leagues": [l for l in leagues if l["matches"]],
    }


def main() -> int:
    dry = "--dry" in sys.argv
    print("· ESPN …")
    espn = espn_all()
    fixtures = build_fixtures(espn)
    print("· يلا كورة …")
    yalla = build_yalla()
    out = {"fixtures": fixtures, "yalla": yalla}
    if dry:
        print(json.dumps(out, ensure_ascii=False)[:1500])
    else:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("✓ جدول %d دوري · نتائج %d دوري · يلا كورة %d بطولة · %d شعار"
          % (len(fixtures["leagues"]), len(fixtures["results"]),
             len(yalla["leagues"]), len(fixtures["logos"])))
    print("  ", fixtures["updated"], "|", yalla["updated"])
    if not dry:
        print("  → data/fixtures.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
