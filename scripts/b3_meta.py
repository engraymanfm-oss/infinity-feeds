# -*- coding: utf-8 -*-
"""بيانات إضافية لـ«الزبدة في 3 نقاط» في الأفلام والأنمي — نسخة infinity-feeds.

السبب: النقطتان 2 و3 كانتا تكرران ما هو مكتوب أسفل البطاقة (التقييم والسنة
والتصنيف وعدد الحلقات). هنا نجلب معلومات جديدة غير مكررة:

* الأفلام — من Wikidata (بمعرّف IMDb): المخرج، شركة الإنتاج، المدة، اللغة، البلد.
* الأنمي — من AniList GraphQL: الاستوديو، المصدر (مانغا/رواية خفيفة/عمل أصلي)، الوسوم.

نسخة المستودع العام: بلا صفحة ولا واجهة. المعرّفات تُقرأ من كتالوجات المستودع نفسها
(`data/movies-top30.json` · `data/anime-top30.json` · `data/anime-catalog.json`)،
والنتيجة تُكتب ملفًا واحدًا يقرأه أي عميل:

    data/b3-meta.json = {"at": ..., "movies": {...}, "anime": {...}}

والمفتاحان `movies` و`anime` بنفس شكل `MV_META` و`AN_META` في صفحة المنصة:
`movies[ttXXXXXXX] = [المخرج, الإنتاج, المدة, البلد]` و
`anime[anilistId] = [الاستوديو, المصدر, الوسوم, الشعبية, المفضّلة]`.

الكاش محلي `scripts/b3-meta-cache.json` فلا يتكرر أي طلب، ويُجلب في التشغيل
الواحد الجديد فقط (بسقف `B3_MAX_NEW` معرّفًا، والافتراضي 800).

    python3 scripts/b3_meta.py               # يجلب الناقص ويكتب الخرائط
    python3 scripts/b3_meta.py --report      # يطبع التغطية فقط
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = DATA / "b3-meta.json"
CACHE = ROOT / "scripts" / "b3-meta-cache.json"
MOVIES_CAT = DATA / "movies-top30.json"
ANIME_TOP = DATA / "anime-top30.json"
ANIME_CAT = DATA / "anime-catalog.json"
MAX_NEW = int(os.environ.get("B3_MAX_NEW", "800") or 800)
UA = "InfinityFeeds/1 (https://github.com/engraymanfm-oss/infinity-feeds)"

SOURCES_AR = {
    "ORIGINAL": "عمل أصلي", "MANGA": "مانغا", "LIGHT_NOVEL": "رواية خفيفة",
    "VISUAL_NOVEL": "رواية مرئية", "VIDEO_GAME": "لعبة فيديو", "NOVEL": "رواية",
    "DOUJINSHI": "دوجينشي", "ANIME": "أنمي", "WEB_MANGA": "مانغا ويب",
    "COMIC": "كوميك", "LIVE_ACTION": "عمل حقيقي", "GAME": "لعبة", "MUSIC": "أغنية",
    "PICTURE_BOOK": "كتاب مصور", "OTHER": "مصدر آخر", "MULTIMEDIA_PROJECT": "مشروع متعدد",
    "CARD_GAME": "لعبة بطاقات", "4_KOMA_MANGA": "مانغا 4 كوما", "MANHWA": "مانهوا",
    "MANHUA": "مانهوا صينية",
}

TAG_AR = {
    "Action": "أكشن", "Adventure": "مغامرة", "Comedy": "كوميديا", "Drama": "دراما",
    "Fantasy": "فانتازيا", "Horror": "رعب", "Mystery": "غموض", "Romance": "رومانسية",
    "Sci-Fi": "خيال علمي", "Slice of Life": "شريحة من الحياة", "Sports": "رياضة",
    "Supernatural": "خارق للطبيعة", "Thriller": "تشويق", "Psychological": "نفسي",
    "Historical": "تاريخي", "Music": "موسيقى", "Mecha": "ميكا", "Space": "فضاء",
    "Military": "عسكري", "School": "مدرسي", "Shounen": "شونن", "Seinen": "سينين",
    "Shoujo": "شوجو", "Josei": "جوسي", "Kids": "أطفال", "Ecchi": "إيتشي",
    "Gore": "دموي", "Isekai": "إيسيكاي", "Time Skip": "قفز زمني", "Anti-Hero": "بطل مضاد",
    "Ensemble Cast": "طاقم جماعي", "Female Protagonist": "بطلة أنثى",
    "Male Protagonist": "بطل ذكر", "Primarily Adult Cast": "أبطال بالغون",
    "Coming of Age": "نضوج", "Philosophy": "فلسفة", "Crime": "جريمة",
    "Politics": "سياسة", "Survival": "بقاء", "War": "حرب", "Magic": "سحر",
    "Demons": "شياطين", "Vampire": "مصاصو دماء", "Post-Apocalypse": "ما بعد الكارثة",
    "Cyberpunk": "سايبربانك", "Steampunk": "ستيمبانك", "Detective": "تحقيق",
    "Police": "شرطة", "Mafia": "مافيا", "Delinquents": "مشاغبون",
    "Otaku Culture": "ثقافة أوتاكو", "Parody": "محاكاة ساخرة", "Satire": "نقد ساخر",
    "Tragedy": "تراجيديا", "Revenge": "انتقام", "Family": "عائلة", "Parenting": "تربية",
    "Marriage": "زواج", "Work": "عمل", "Food": "طعام", "Travel": "سفر",
    "Iyashikei": "علاجي هادئ", "Episodic": "حلقات منفصلة", "Anthology": "مختارات",
    "Nonlinear Order": "ترتيب غير خطي", "Plot Twists": "تحولات مفاجئة",
    "Super Power": "قوى خارقة", "Martial Arts": "فنون قتالية", "Samurai": "ساموراي",
    "Ninja": "نينجا", "Pirates": "قراصنة", "Guns": "أسلحة نارية", "Terrorism": "إرهاب",
    "Fugitive": "هارب", "College": "جامعة", "Urban": "مدينة", "Rural": "ريف",
    "Workplace": "بيئة عمل", "Idol": "أيدول", "Gambling": "مقامرة", "Video Games": "ألعاب فيديو",
    "Virtual Reality": "واقع افتراضي", "Artificial Intelligence": "ذكاء اصطناعي",
    "Robots": "روبوتات", "Aliens": "كائنات فضائية", "Dystopian": "ديستوبيا",
    "Time Travel": "سفر بالزمن", "Reincarnation": "تقمص", "Cooking": "طبخ",
    "Medicine": "طب", "Economics": "اقتصاد", "Journalism": "صحافة", "Law": "قانون",
    "Award Winning": "حاصل على جوائز", "Iyashikei": "علاجي هادئ", "Gag Humor": "كوميديا مواقف",
    "Slapstick": "كوميديا حركية", "Romantic Subtext": "تلميح رومانسي",
    "Female Harem": "حريم نسائي", "Male Harem": "حريم ذكوري", "Love Triangle": "مثلث حب",
    "Monster Girl": "فتيات وحوش", "Gyaru": "غيارو", "Ojou-sama": "سيدة أرستقراطية",
    "Kuudere": "كووديري", "Tsundere": "تسونديري", "Yandere": "يانديري",
    "Chuunibyou": "تشونيبيو", "Age Gap": "فارق عمري", "Arranged Marriage": "زواج مرتب",
    "Family Life": "حياة عائلية", "Pregnancy": "حمل", "Childcare": "رعاية أطفال",
    "Slavery": "عبودية", "Feudal": "إقطاعي", "Nobility": "نبلاء", "Royalty": "ملكية",
    "Dragons": "تنانين", "Elves": "إلف", "Monsters": "وحوش", "Ghosts": "أشباح",
    "Youkai": "يوكاي", "Mythology": "أساطير", "Religion": "دين", "Superhero": "سوبر هيرو",
    "Supervillain": "شرير خارق", "Espionage": "تجسس", "Mafia": "مافيا",
    "Serial Killer": "قاتل متسلسل", "Suicide": "انتحار", "Bullying": "تنمّر",
    "Disability": "إعاقة", "Rehabilitation": "تأهيل", "Mental Illness": "مرض نفسي",
    "Amnesia": "فقدان ذاكرة", "Hikikomori": "انعزال", "NEET": "نيت", "Otaku": "أوتاكو",
    "Photography": "تصوير", "Calligraphy": "خط", "Painting": "رسم", "Dance": "رقص",
    "Theater": "مسرح", "Band": "فرقة موسيقية", "Idol": "أيدول", "Cute Girls": "فتيات لطيفات",
    "Cute Boys": "فتيان لطيفون", "Erotica": "غزل", "Softcore": "مشاهد خفيفة",
}


def fetch(url: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 60) -> bytes:
    h = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ─────────────────────────── الأفلام: Wikidata
def wikidata(ids: list[str]) -> dict:
    out = {}
    for start in range(0, len(ids), 55):
        batch = ids[start:start + 55]
        values = " ".join('"%s"' % i for i in batch)
        q = """SELECT ?imdb ?dirLabel ?prodLabel ?dur ?langLabel ?countryLabel WHERE {
  VALUES ?imdb { %s }
  ?film wdt:P345 ?imdb .
  OPTIONAL { ?film wdt:P57 ?dir . }
  OPTIONAL { ?film wdt:P272 ?prod . }
  OPTIONAL { ?film wdt:P2047 ?dur . }
  OPTIONAL { ?film wdt:P364 ?lang . }
  OPTIONAL { ?film wdt:P495 ?country . }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "ar,en". }
} LIMIT 9000""" % values
        url = "https://query.wikidata.org/sparql?format=json&query=" + urllib.parse.quote(q)
        try:
            d = json.loads(fetch(url, headers={"Accept": "application/sparql-results+json"}))
        except Exception as exc:                                # noqa: BLE001
            print("  !! Wikidata:", exc, file=sys.stderr)
            continue
        for b in d["results"]["bindings"]:
            imdb = b.get("imdb", {}).get("value", "")
            if not imdb:
                continue
            row = out.setdefault(imdb, {"dir": "", "prod": [], "dur": None, "lang": "", "country": ""})
            dv = b.get("dirLabel", {}).get("value", "")
            if dv and not row["dir"]:
                row["dir"] = dv
            pv = b.get("prodLabel", {}).get("value", "")
            if pv and pv not in row["prod"] and len(row["prod"]) < 2:
                row["prod"].append(pv)
            du = b.get("dur", {}).get("value", "")
            if du:
                try:
                    row["dur"] = int(float(du))
                except ValueError:
                    pass
            lv = b.get("langLabel", {}).get("value", "")
            if lv and not row["lang"]:
                row["lang"] = lv
            cv = b.get("countryLabel", {}).get("value", "")
            if cv and not row["country"]:
                row["country"] = cv
        print("  · Wikidata %d/%d" % (min(start + 55, len(ids)), len(ids)))
        time.sleep(0.4)
    return out


# ─────────────────────────── الأنمي: AniList
def anilist(ids: list[int]) -> dict:
    q = ("query($ids:[Int]){Page(page:1,perPage:50){media(id_in:$ids){id isAdult "
         "studios(isMain:true){nodes{name}} source popularity favourites "
         "tags{name rank} duration format episodes}}}")
    out = {}
    for start in range(0, len(ids), 50):
        batch = ids[start:start + 50]
        d = None
        for attempt in range(6):
            try:
                raw = fetch("https://graphql.anilist.co",
                            data=json.dumps({"query": q, "variables": {"ids": batch}}).encode(),
                            headers={"Content-Type": "application/json", "Accept": "application/json"})
                d = json.loads(raw)
                break
            except Exception as exc:                            # noqa: BLE001
                msg = str(exc)
                wait = 25 * (attempt + 1) if "429" in msg else 3
                print("  !! AniList:", msg, "— انتظار", wait, "ثانية", file=sys.stderr)
                time.sleep(wait)
        if d is None:
            continue
        time.sleep(0.75)
        for m in ((d.get("data") or {}).get("Page") or {}).get("media") or []:
            if m.get("isAdult"):
                continue
            st = [n["name"] for n in ((m.get("studios") or {}).get("nodes") or []) if n.get("name")]
            tags = sorted([t for t in (m.get("tags") or []) if t.get("name")],
                          key=lambda t: -(t.get("rank") or 0))
            out[str(m["id"])] = {
                "studio": st[0] if st else "",
                "source": m.get("source") or "",
                "tags": [t["name"] for t in tags[:6]],
                "pop": m.get("popularity") or 0,
                "fav": m.get("favourites") or 0,
            }
        if start % 1000 == 0:
            print("  · AniList %d/%d" % (min(start + 50, len(ids)), len(ids)))
        time.sleep(0.12)
    return out


# ─────────────── معرّفات العناصر: من كتالوجات المستودع لا من صفحة
ANILIST_RE = re.compile(r"anilist\.co/anime/(\d+)")
IMDB_RE = re.compile(r"tt\d{6,9}")


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:                                           # noqa: BLE001
        return {}


def movie_ids() -> list[str]:
    """معرّفات IMDb من data/movies-top30.json (حقل id أو رابط IMDb)."""
    ids: set[str] = set()
    cat = load_json(MOVIES_CAT)
    for rec in (cat.get("genres") or {}).values():
        for it in (rec or {}).get("items") or []:
            i = str(it.get("id") or "").strip()
            if IMDB_RE.fullmatch(i):
                ids.add(i)
                continue
            m = IMDB_RE.search(str(it.get("u") or ""))
            if m:
                ids.add(m.group(0))
    return sorted(ids)


def anime_ids() -> list[int]:
    """معرّفات AniList من data/anime-top30.json وdata/anime-catalog.json."""
    ids: set[int] = set()
    for rec in ((load_json(ANIME_TOP).get("genres") or {}).values()):
        for it in (rec or {}).get("items") or []:
            m = ANILIST_RE.search(str(it.get("u") or ""))
            if m:
                ids.add(int(m.group(1)))
    cat = load_json(ANIME_CAT)
    for part in ("recent", "upcoming"):
        for it in cat.get(part) or []:
            m = ANILIST_RE.search(str(it.get("u") or ""))
            if m:
                ids.add(int(m.group(1)))
    return sorted(ids)


def compile_maps(mv_cache: dict, an_cache: dict) -> tuple[dict, dict]:
    mv = {}
    for tt, r in mv_cache.items():
        if not (r.get("dir") or r.get("prod") or r.get("dur")):
            continue
        mv[tt] = [r.get("dir", ""), "، ".join(r.get("prod") or []), r.get("dur"),
                  r.get("country", "")]
    an = {}
    for aid, r in an_cache.items():
        tags = [TAG_AR[t] for t in r.get("tags", []) if t in TAG_AR][:2]
        an[aid] = [r.get("studio", ""), SOURCES_AR.get(r.get("source", ""), ""), "، ".join(tags),
                   r.get("pop", 0), r.get("fav", 0)]
    return mv, an


def main() -> int:
    report = "--report" in sys.argv
    cache = {"movies": {}, "anime": {}}
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text(encoding="utf-8"))
        except Exception:                                       # noqa: BLE001
            pass
    mv_known = cache.get("movies") or {}
    an_known = cache.get("anime") or {}
    tts = movie_ids()
    aids = anime_ids()
    print("· الأفلام في الكتالوج:", len(tts), "· المتاح منها:", sum(1 for t in tts if t in mv_known))
    print("· الأنمي في الكتالوج:", len(aids), "· المتاح منه:", sum(1 for a in aids if str(a) in an_known))
    if not report:
        miss_mv = [t for t in tts if t not in mv_known][:MAX_NEW]
        if miss_mv:
            print("· جلب ويكيداتا لـ", len(miss_mv), flush=True)
            for k in range(0, len(miss_mv), 275):
                chunk = miss_mv[k:k + 275]
                mv_known.update(wikidata(chunk))
                cache["movies"], cache["anime"] = mv_known, an_known
                CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        miss_an = [a for a in aids if str(a) not in an_known][:MAX_NEW]
        if miss_an:
            print("· جلب AniList لـ", len(miss_an), flush=True)
            for k in range(0, len(miss_an), 450):
                chunk = miss_an[k:k + 450]
                an_known.update(anilist(chunk))
                cache["movies"], cache["anime"] = mv_known, an_known
                CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        cache["movies"], cache["anime"] = mv_known, an_known
        CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        mv, an = compile_maps(mv_known, an_known)
        DATA.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps({
            "at": datetime.now(timezone(timedelta(hours=3))).replace(microsecond=0).isoformat(),
            "src": "Wikidata (IMDb) + AniList",
            "movies": mv,
            "anime": an,
        }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print("✓ MV_META", len(mv), "· AN_META", len(an), "→ data/b3-meta.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
