# -*- coding: utf-8 -*-
"""مواعيد برشلونة الحقيقية (الليغا + دوري الأبطال + الكأس) من ESPN.

يُستدعى من `update_news.py` في كل تحديث، ومن سطر الأوامر:

    python3 scripts/barca_fixtures.py            # آخر 5 نتائج + كل القادم (60 يومًا)
    python3 scripts/barca_fixtures.py --json     # يطبع JSON فقط

المصدر: site.api.espn.com (soccer/esp.1 · uefa.champions · esp.copa_del_rey).
كل المواعيد تُحوَّل إلى توقيت الرياض (UTC+3) قبل الكتابة، ولا يُكتب موعد بغير مصدر.
"""
from __future__ import annotations

import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

ESPN = "https://site.api.espn.com/apis/site/v2/sports/soccer/%s/scoreboard?dates=%s"
COMPS = {
    "esp.1": "لا ليغا",
    "uefa.champions": "دوري أبطال أوروبا",
    "esp.copa_del_rey": "كأس الملك",
}
TEAM_ID = "83"          # FC Barcelona على ESPN
RIYADH = timezone(timedelta(hours=3))
UA = ("InfinityPlatform/1.0 (barca fixtures; "
      "https://engraymanfm-oss.github.io/infinity-platform/)")

AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]

# أسماء عربية للفرق التي تظهر في جدول برشلونة
AR_TEAMS = {
    "Barcelona": "برشلونة",
    "Deportivo": "ديبورتيفو",
    "Deportivo de A Coruña": "ديبورتيفو لاكورونيا",
    "Atlético Madrid": "أتلتيكو مدريد",
    "Atletico Madrid": "أتلتيكو مدريد",
    "Real Madrid": "ريال مدريد",
    "Real Sociedad": "ريال سوسيداد",
    "Real Betis": "ريال بيتيس",
    "Sevilla": "إشبيلية",
    "Valencia": "فالنسيا",
    "Villarreal": "فياريال",
    "Osasuna": "أوساسونا",
    "Celta Vigo": "سيلتا فيغو",
    "Getafe": "خيتافي",
    "Espanyol": "إسبانيول",
    "Elche": "إلتشي",
    "Levante": "ليفانتي",
    "Rayo Vallecano": "رايو فاييكانو",
    "Athletic Club": "أتلتيك بلباو",
    "Alavés": "ألافيس",
    "Alaves": "ألافيس",
    "Racing Santander": "راسينغ سانتاندير",
    "Girona": "خيرونا",
    "Mallorca": "مايوركا",
    "Almeria": "ألميريا",
    "Almería": "ألميريا",
    "Real Valladolid": "بلد الوليد",
    "Las Palmas": "لاس بالماس",
    "Overport": "",
    "Paris Saint-Germain": "باريس سان جيرمان",
    "Galatasaray": "غلطة سراي",
    "Feyenoord Rotterdam": "فينورد",
    "Aston Villa": "أستون فيلا",
    "Sabah FK": "صبا",
    "Inter Milan": "إنتر ميلان",
    "Bayern Munich": "بايرن ميونخ",
    "Arsenal": "أرسنال",
    "Liverpool": "ليفربول",
    "Dortmund": "دورتموند",
    "Borussia Dortmund": "دورتموند",
    "Benfica": "بنفيكا",
    "Atalanta": "أتالانتا",
    "Juventus": "يوفنتوس",
    "Sporting CP": "سبورتنغ لشبونة",
    "Manchester City": "مانشستر سيتي",
    "Málaga": "ملقا",
    "Malaga": "ملقا",
    "Como": "كومو",
    "Bologna": "بولونيا",
    "Club Brugge": "كلوب بروج",
    "Monaco": "موناكو",
    "Ajax": "أياكس",
    "PSV": "آيندهوفن",
    "PSV Eindhoven": "آيندهوفن",
    "Napoli": "نابولي",
    "Chelsea": "تشيلسي",
    "Tottenham Hotspur": "توتنهام",
    "Newcastle United": "نيوكاسل",
    "Bayer Leverkusen": "باير ليفركوزن",
    "Eintracht Frankfurt": "آينتراخت فرانكفورت",
    "Union Saint-Gilloise": "سانت خيلواز",
    "Olympiacos": "أولمبياكوس",
    "Slavia Prague": "سلافيا براغ",
    "Copenhagen": "كوبنهاغن",
    "Kairat Almaty": "كايرات",
    "Pafos": "بافوس",
    "Qarabag": "قره باغ",
}


def ar_team(name: str) -> str:
    return AR_TEAMS.get(name, name)


def get(comp: str, day: str, tries: int = 3) -> dict:
    url = ESPN % (comp, day)
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            if i == tries - 1:
                return {}
    return {}


def event_row(ev: dict, comp: str) -> dict | None:
    comps = (ev.get("competitions") or [{}])[0]
    teams = comps.get("competitors") or []
    if len(teams) < 2:
        return None
    ids = {str(t.get("id")) for t in teams}
    if TEAM_ID not in ids:
        return None
    home = next(t for t in teams if t.get("homeAway") == "home")
    away = next(t for t in teams if t.get("homeAway") == "away")
    dt = datetime.fromisoformat(ev["date"].replace("Z", "+00:00")).astimezone(RIYADH)
    status = ((comps.get("status") or {}).get("type") or {})
    state = status.get("state") or ""
    desc = status.get("shortDetail") or status.get("description") or ""
    def score_of(side: dict):
        sc = side.get("score")
        if isinstance(sc, dict):
            sc = sc.get("value", sc.get("displayValue"))
        try:
            return int(float(sc))
        except (TypeError, ValueError):
            return None

    hval = score_of(home)
    aval = score_of(away)
    hn = (home.get("team") or {}).get("displayName") or ""
    an = (away.get("team") or {}).get("displayName") or ""
    return {
        "state": state,
        "minute": status.get("shortDetail") or "",
        "iso": dt.strftime("%Y-%m-%dT%H:%M"),
        "d": "%s %d %s" % (AR_DAYS[dt.weekday()], dt.day, AR_MONTHS[dt.month - 1]),
        "c": COMPS.get(comp, comp),
        "m": "%s × %s" % (ar_team(hn), ar_team(an)),
        "t": "%02d:%02d" % (dt.hour, dt.minute),
        "home": hn == "Barcelona",
        "hs": hval,
        "as": aval,
        "desc": desc,
        "venue": (comps.get("venue") or {}).get("fullName") or "",
    }


def collect(days_ahead: int = 60, results: int = 5) -> dict:
    today = datetime.now(RIYADH).date()
    days = [(today + timedelta(days=i)).strftime("%Y%m%d") for i in range(-10, days_ahead + 1)]
    jobs = [(comp, day) for comp in COMPS for day in days]
    rows: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        for (comp, _day), data in zip(jobs, ex.map(lambda j: get(*j), jobs)):
            for ev in data.get("events") or []:
                row = event_row(ev, comp)
                if row:
                    rows[row["iso"] + row["m"]] = row
    allrows = sorted(rows.values(), key=lambda r: r["iso"])
    now = datetime.now(RIYADH).strftime("%Y-%m-%dT%H:%M")
    live = [r for r in allrows if r["state"] == "in"]
    past = [r for r in allrows if r["state"] == "post"][-results:]
    future = [r for r in allrows if r["state"] == "pre" and r["iso"] >= now]
    return {"updated": datetime.now(RIYADH).strftime("%Y-%m-%dT%H:%M"),
            "src": "ESPN", "live": live, "results": past, "fixtures": future, "all": allrows}


def main() -> None:
    data = collect()
    if "--json" in sys.argv:
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return
    for r in data["results"]:
        print("نتيجة", r["iso"], r["m"], "%s-%s" % (r["hs"], r["as"]), r["c"])
    for r in data["fixtures"]:
        print("قادم ", r["iso"], r["m"], r["t"], r["c"])


if __name__ == "__main__":
    main()
