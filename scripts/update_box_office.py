#!/usr/bin/env python3
"""Infinity — تحديث شباك التذاكر السعودي كل 3 ساعات داخل دورة News Feeds.

المصادر (كلٌّ منها مستقل: فشل واحد لا يمسح شيئًا):
  1) muvi Cinemas  — واجهة films الرسمية (SHOWING_NOW + COMING_SOON):
     العنوان والتصنيفات والتصنيف العمري والمدة والملخص والبوستر والتريلر وتاريخ الإصدار.
  2) VOX Cinemas KSA — صفحتا What's On وComing Soon الرسميتان (تأكيد عرض السلسلة)،
     وصفحة الفيلم لاستخراج تاريخ الإصدار والبوستر عند الحاجة.
  3) TMDB (region=SA) — now_playing + upcoming بالعربية: عنوان عربي وملخص عربي وبوستر.

المخرج: data/box-office.json بنفس بنية الواجهة (updated, chains, genres, items, voxLinks)
مع حقول تاريخ حقيقية: updatedAt (ISO +03:00) · updatedDate · updatedTime · updatedTs · source.

قواعد الحماية:
  - إن فشلت كل المصادر: لا يُكتب الملف إطلاقًا (exit 0) وتبقى النسخة السابقة كما هي.
  - الدمج لا الحذف: العناوين القادمة الموثقة بتاريخ مستقبلي تبقى، والعناوين المعروضة
    تُسقط فقط إذا نجح مصدر سلاسل وأكد أنها لم تعد في قوائمه.
  - سلاسل العرض تُذكر فقط إذا أكدها مصدر حقيقي هذه الدورة؛ الروابط الموثقة السابقة تبقى.
"""
from __future__ import annotations

import html as html_mod
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "box-office.json"
RIYADH = timezone(timedelta(hours=3))
# ملاحظة: muvi يرفض Accept-Language بقيمة مركبة، وVOX يحجب User-Agent المتصفحي.
# لذلك نرسل لكل مصدر ترويساته الدنيا فقط (الباقي بلا ترويسات).
MUVI_API = "https://api-gateway.prod.muvicinemas.com/api/v1"
VOX = "https://ksa.voxcinemas.com"
TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p/w500"
TMDB_KEY = (os.environ.get("TMDB_API_KEY") or "").strip()

MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

GENRE_AR = {
    "action": "أكشن", "adventure": "مغامرة", "animation": "أنيميشن",
    "comedy": "كوميديا", "crime": "جريمة", "documentary": "وثائقي",
    "drama": "دراما", "family": "عائلي", "fantasy": "فانتازيا",
    "history": "تاريخي", "horror": "رعب", "music": "موسيقي",
    "musical": "موسيقي", "mystery": "غموض", "romance": "رومانسي",
    "scifi": "خيال علمي", "sci-fi": "خيال علمي", "science fiction": "خيال علمي",
    "thriller": "إثارة", "war": "حربي", "western": "غربي",
    "biography": "سيرة", "sport": "رياضي", "superhero": "أكشن",
    "tv movie": "دراما",
}
TMDB_GENRE_AR = {
    28: "أكشن", 12: "مغامرة", 16: "أنيميشن", 35: "كوميديا", 80: "جريمة",
    99: "وثائقي", 18: "دراما", 10751: "عائلي", 14: "فانتازيا", 36: "تاريخي",
    27: "رعب", 10402: "موسيقي", 9648: "غموض", 10749: "رومانسي",
    878: "خيال علمي", 10770: "دراما", 53: "إثارة", 10752: "حربي", 37: "غربي",
}
LANG_AR = {
    "english": "إنجليزي", "arabic": "عربي", "hindi": "هندي", "tamil": "تاميلي",
    "malayalam": "مالايالام", "telugu": "تيلوغو", "kannada": "كانادا",
    "turkish": "تركي", "japanese": "ياباني", "korean": "كوري",
    "indonesian": "إندونيسي", "filipino": "فلبيني", "tagalog": "فلبيني",
    "urdu": "أردي", "bengali": "بنغالي", "french": "فرنسي", "spanish": "إسباني",
    "german": "ألماني", "italian": "إيطالي", "russian": "روسي",
    "chinese": "صيني", "mandarin": "صيني", "thai": "تايلاندي", "persian": "فارسي",
    "marathi": "ماراثي", "punjabi": "بنجابي", "gujarati": "غوجاراتي",
}
LANG_CODE_AR = {
    "en": "إنجليزي", "ar": "عربي", "hi": "هندي", "ta": "تاميلي", "ml": "مالايالام",
    "te": "تيلوغو", "kn": "كانادا", "tr": "تركي", "ja": "ياباني", "ko": "كوري",
    "id": "إندونيسي", "tl": "فلبيني", "ur": "أردي", "bn": "بنغالي", "fr": "فرنسي",
    "es": "إسباني", "de": "ألماني", "it": "إيطالي", "ru": "روسي", "zh": "صيني",
    "th": "تايلاندي", "fa": "فارسي", "mr": "ماراثي", "pa": "بنجابي", "gu": "غوجاراتي",
}


# ---------------------------------------------------------------- شبكة
def http(url, timeout=25, retries=2, headers=None):
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers or {})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as exc:  # noqa: BLE001
            last = exc
            if i < retries:
                time.sleep(1.5 * (i + 1))
    raise last


def http_text(url, **kw):
    return html_mod.unescape(http(url, **kw).decode("utf-8", "replace"))


def http_json(url, **kw):
    return json.loads(http(url, **kw).decode("utf-8", "replace"))


# ---------------------------------------------------------------- نصوص
QUALIFIER = (
    r"arabic|egyptian|hindi|tamil|malayalam|telugu|kannada|turkish|japanese|korean|"
    r"indonesian|filipino|urdu|bengali|french|spanish|german|italian|russian|chinese|"
    r"thai|persian|marathi|punjabi|dubbed|dub|re-?release|infinity vision|"
    r"preview screening|preview|advance booking|imax|4dx|screen ?x|atmos"
)
PAREN_CUT = re.compile(
    r"\s*[\(\[]\s*(?:[a-z\s&'-]*\b(?:" + QUALIFIER + r")\b[a-z\s&'-]*)\s*[\)\]]",
    re.I,
)
SUFFIX_CUT = re.compile(r"\s*[-–—:]?\s*(?:preview screening|preview|advance booking)\s*$", re.I)


def clean_title(s: str) -> str:
    s = (s or "").strip()
    for _ in range(3):
        s = PAREN_CUT.sub("", s)
    s = SUFFIX_CUT.sub("", s)
    s = re.sub(r"\s*[\(\[]\s*(?:إعادة\s*إصدار|اعادة\s*اصدار|إعادة\s*عرض|مدبلج|دبلجة|نسخة\s*عربية|نسخة\s*مدبلجة)\s*[\)\]]", "", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" -–—:")
    return s


def norm_key(s: str) -> str:
    """مفتاح مطابقة: بلا تشكيل ولا علامات ولا أقواس ولا مؤهلات لغة/نسخة."""
    s = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", s or "")
    s = clean_title(s)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower().replace("&", " and ")
    s = re.sub(r"\b(re release|rerelease)\b", " ", s)
    s = re.sub(r"[^a-z0-9\u0600-\u06ff]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^(the|a|an) ", "", s)
    return s


def slugify(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return re.sub(r"-{2,}", "-", s).strip("-") or "movie"


def ar_genres(names) -> list[str]:
    out = []
    for n in names or []:
        a = GENRE_AR.get(str(n).strip().lower())
        if a and a not in out:
            out.append(a)
    return out


def ar_lang(name: str | None, code: str | None = None) -> str:
    if name:
        a = LANG_AR.get(str(name).strip().lower())
        if a:
            return a
        if str(name).strip():
            return str(name).strip()
    return LANG_CODE_AR.get((code or "").lower(), "")


def ar_runtime(minutes) -> tuple[str, str]:
    try:
        m = int(minutes or 0)
    except (TypeError, ValueError):
        return "", ""
    if m <= 0:
        return "", ""
    h, mm = divmod(m, 60)
    if h == 1:
        hs = "ساعة"
    elif h == 2:
        hs = "ساعتان"
    elif h >= 3:
        hs = f"{h} ساعات"
    else:
        hs = ""
    if mm == 1:
        ms = "دقيقة"
    elif mm == 2:
        ms = "دقيقتان"
    else:
        ms = f"{mm} دقيقة"
    short = f"{h}س {mm}د" if h and mm else (f"{h}س" if h else f"{mm}د")
    long = " و".join(x for x in (hs, ms if mm else "") if x)
    return short, long


def iso_date(raw) -> str:
    """يقبل ISO أو '24 December 2026' ويعيد YYYY-MM-DD."""
    s = str(raw or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.match(r"^(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})$", s)
    if m:
        try:
            d = datetime.strptime(f"{m.group(1)} {m.group(2)[:3]} {m.group(3)}", "%d %b %Y")
            return d.strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def today_riyadh() -> str:
    return datetime.now(RIYADH).strftime("%Y-%m-%d")


def same_movie(a: str, b: str) -> bool:
    """عنوانان لنفس الفيلم رغم اختلاف التهجئة/الاختصار (بلا دمج العناوين القصيرة)."""
    ta, tb = set(a.split()), set(b.split())
    small = min(len(ta), len(tb))
    if small < 3:
        return False
    return len(ta & tb) / small >= 0.8


# ---------------------------------------------------------------- المصادر
def muvi_films(kind: str) -> list[dict]:
    url = f"{MUVI_API}/films?limit=100&page=1&type={kind}"
    data = http_json(url, timeout=30, headers={"Accept": "application/json"})
    return data.get("data") or []


def muvi_record(it: dict, kind: str) -> dict:
    title = clean_title(it.get("title") or it.get("titleTag") or "")
    rating = ((it.get("rate") or {}).get("title") or "").strip()
    short, long = ar_runtime(it.get("runtime"))
    date = iso_date(it.get("releaseDate"))
    return {
        "title": title,
        "en": title,
        "date": date,
        "genres": ar_genres([g.get("name") for g in it.get("genres") or []]),
        "rating": rating,
        "lang": ar_lang(it.get("movieLang")),
        "syn": (it.get("synopsis") or "").replace("\r", " ").replace("\n", " ").strip(),
        "img": it.get("image") or it.get("coverUrl") or "",
        "dur": short,
        "dur2": long,
        "chains": {"muvi"},
        "urls": {"muvi": "https://www.muvicinemas.com/en/movies/" + (it.get("uniqueName") or slugify(title))},
        "kind": kind,
        "tmdb": None,
    }


def vox_list(path: str) -> list[dict]:
    h = http_text(f"{VOX}/movies/{path}", timeout=45, retries=1)
    out = []
    for m in re.finditer(r'<article[^>]*class="movie-summary"[^>]*>', h):
        block = h[m.start():m.start() + 2500]
        slug = re.search(r'data-slug="([^"]+)"', block)
        title = re.search(r'data-title="([^"]*)"', block)
        if not slug or not title:
            continue
        img = re.search(r'<img[^>]+class="poster"[^>]+src="([^"]+)"', block) or \
            re.search(r'<img[^>]+src="([^"]+)"[^>]+class="poster"', block)
        rate = re.search(r'class="classification[^"]*"\s*>([^<]+)<', block)
        lang = re.search(r'Language:</strong>\s*([^<]+)<', block)
        out.append({
            "slug": slug.group(1),
            "title": clean_title(title.group(1)),
            "img": img.group(1) if img else "",
            "rating": rate.group(1).strip() if rate else "",
            "lang": ar_lang(lang.group(1)) if lang else "",
        })
    return out


def vox_ar_titles() -> dict:
    """عناوين عربية حقيقية من صفحات VOX العربية (بلا مفتاح) — slug -> عنوان."""
    out = {}
    for path in ("whatson", "comingsoon"):
        h = http_text(f"{VOX}/ar/movies/{path}", timeout=45, retries=1)
        for tag in re.findall(r'<article[^>]*class="movie-summary"[^>]*>', h):
            slug = re.search(r'data-slug="([^"]+)"', tag)
            title = re.search(r'data-title="([^"]*)"', tag)
            if not slug or not title:
                continue
            t = clean_title(html_mod.unescape(title.group(1)))
            if re.search(r"[\u0600-\u06FF]", t):
                out[slug.group(1)] = t
    return out


def vox_detail(slug: str) -> dict:
    h = http_text(f"{VOX}/movies/{slug}", timeout=40, retries=1)
    out = {}
    m = re.search(r'<meta property="og:title" content="([^"]*)"', h)
    if m:
        out["title"] = clean_title(m.group(1))
    m = re.search(r'Release Date:</strong>\s*([^<]+)<', h)
    if m:
        out["date"] = iso_date(m.group(1).strip())
    m = re.search(r'Genre:</strong>\s*([^<]+)<', h)
    if m:
        out["genres"] = ar_genres([g.strip() for g in m.group(1).split(",")])
    m = re.search(r'Language:</strong>\s*([^<]+)<', h)
    if m:
        out["lang"] = ar_lang(m.group(1))
    m = re.search(r'class="classification[^"]*"\s*>([^<]+)<', h)
    if m:
        out["rating"] = m.group(1).strip()
    m = re.search(r'<img[^>]+class="poster"[^>]+src="([^"]+)"', h)
    if m:
        out["img"] = m.group(1)
    m = re.search(r"<article>\s*<p>(.*?)</p>", h, re.S)
    if m:
        out["syn"] = re.sub(r"<[^>]+>", " ", m.group(1))
        out["syn"] = re.sub(r"\s+", " ", out["syn"]).strip()
    return out


def tmdb_list(path: str) -> list[dict]:
    if not TMDB_KEY:
        raise RuntimeError("TMDB_API_KEY غير موجود")
    q = urllib.parse.urlencode({"api_key": TMDB_KEY, "region": "SA",
                                "language": "ar-SA", "page": "1"})
    data = http_json(f"{TMDB_API}{path}?{q}", timeout=30)
    out = []
    for m in data.get("results") or []:
        out.append({
            "title": clean_title(m.get("title") or ""),
            "orig": clean_title(m.get("original_title") or ""),
            "date": iso_date(m.get("release_date")),
            "overview": (m.get("overview") or "").strip(),
            "poster": (TMDB_IMG + m["poster_path"]) if m.get("poster_path") else "",
            "genres": [TMDB_GENRE_AR[g] for g in (m.get("genre_ids") or []) if g in TMDB_GENRE_AR],
            "lang": LANG_CODE_AR.get((m.get("original_language") or "").lower(), ""),
            "year": (m.get("release_date") or "")[:4],
        })
    return out


# ---------------------------------------------------------------- البناء
def build() -> dict:
    existing = {}
    old = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
            for it in old.get("items") or []:
                for fld in ("t", "en", "syn"):
                    if it.get(fld):
                        it[fld] = html_mod.unescape(it[fld])
                for key in (it.get("en"), it.get("t")):
                    k = norm_key(key or "")
                    if k:
                        existing.setdefault(k, it)
                        break
        except Exception as exc:  # noqa: BLE001
            print(f"   !! box-office.json السابق تالف: {exc}", file=sys.stderr)

    records: dict[str, dict] = {}
    ok = []
    fails = []
    today = today_riyadh()

    # 1) muvi
    for kind in ("SHOWING_NOW", "COMING_SOON"):
        try:
            films = muvi_films(kind)
            for f in films:
                rec = muvi_record(f, kind)
                k = norm_key(rec["en"])
                if not k:
                    continue
                if k in records:
                    records[k]["chains"] |= rec["chains"]
                    if not records[k]["urls"].get("muvi"):
                        records[k]["urls"].update(rec["urls"])
                else:
                    records[k] = rec
            ok.append(f"muvi:{kind}({len(films)})")
        except Exception as exc:  # noqa: BLE001
            fails.append(f"muvi:{kind} — {type(exc).__name__}")
            print(f"   !! muvi {kind}: {exc}", file=sys.stderr)

    # 2) VOX (تأكيد السلسلة + تفاصيل ما لا يوجد عند muvi)
    vox_seen = set()
    vox_slug = {}
    vox_only = []
    for path in ("whatson", "comingsoon"):
        try:
            rows = vox_list(path)
            ok.append(f"vox:{path}({len(rows)})")
            for row in rows:
                k = norm_key(row["title"])
                if not k:
                    continue
                vox_seen.add(k)
                vox_slug[k] = row["slug"]
                url = f"{VOX}/movies/{row['slug']}#showtimes"
                if k in records:
                    records[k]["chains"].add("vox")
                    records[k]["urls"]["vox"] = url
                    if not records[k].get("img") and row.get("img"):
                        records[k]["img"] = row["img"]
                    if not records[k].get("rating") and row.get("rating"):
                        records[k]["rating"] = row["rating"]
                elif k not in [norm_key(x["title"]) for x in vox_only]:
                    vox_only.append({"slug": row["slug"], "title": row["title"],
                                     "img": row.get("img", ""), "rating": row.get("rating", ""),
                                     "lang": row.get("lang", ""), "url": url, "key": k})
        except Exception as exc:  # noqa: BLE001
            fails.append(f"vox:{path} — {type(exc).__name__}")
            print(f"   !! vox {path}: {exc}", file=sys.stderr)

    for row in vox_only[:15]:
        try:
            d = vox_detail(row["slug"])
            time.sleep(0.8)
        except Exception as exc:  # noqa: BLE001
            print(f"   !! vox detail {row['slug']}: {type(exc).__name__}", file=sys.stderr)
            d = {}
        title = d.get("title") or row["title"]
        rec = {
            "title": title, "en": title,
            "date": d.get("date", ""),
            "genres": d.get("genres") or [],
            "rating": d.get("rating") or row.get("rating", ""),
            "lang": d.get("lang") or row.get("lang", ""),
            "syn": d.get("syn", ""),
            "img": d.get("img") or row.get("img", ""),
            "dur": "", "dur2": "",
            "chains": {"vox"},
            "urls": {"vox": row["url"]},
            "kind": "VOX",
            "tmdb": None,
        }
        k = norm_key(title)
        if k and k not in records:
            records[k] = rec
            ok.append("vox:details")

    # 2.5) دمج السجلات التي هي فيلم واحد بتهجئتين (muvi/VOX)
    keys = list(records)
    for i, ka in enumerate(keys):
        if ka not in records:
            continue
        for kb in keys[i + 1:]:
            if kb not in records or not same_movie(ka, kb):
                continue
            a, b = records[ka], records.pop(kb)
            a["chains"] |= b["chains"]
            for cid, url in b["urls"].items():
                a["urls"].setdefault(cid, url)
            for fld in ("img", "syn", "date", "rating", "lang"):
                if not a.get(fld) and b.get(fld):
                    a[fld] = b[fld]
            if not a.get("genres") and b.get("genres"):
                a["genres"] = b["genres"]
            ok.append("merge")

    # 2.7) عناوين عربية حقيقية من VOX العربية
    try:
        ar_titles = vox_ar_titles()
        n_ar = 0
        for k, rec in records.items():
            slug = vox_slug.get(k)
            ar = ar_titles.get(slug) if slug else None
            if not ar:
                for cid, url in rec["urls"].items():
                    m = re.search(r"/movies/([a-z0-9-]+)", url or "")
                    if cid == "vox" and m and ar_titles.get(m.group(1)):
                        ar = ar_titles[m.group(1)]
                        break
            if ar:
                rec["ar_title"] = ar
                n_ar += 1
        if ar_titles:
            ok.append(f"vox-ar({n_ar})")
    except Exception as exc:  # noqa: BLE001
        print(f"   !! vox ar: {type(exc).__name__}", file=sys.stderr)

    # 3) TMDB — إثراء عربي (لا يضيف عنوانًا غير مؤكد في السلاسل)
    try:
        tmdb = []
        for path in ("/movie/now_playing", "/movie/upcoming"):
            tmdb += tmdb_list(path)
        ok.append(f"tmdb({len(tmdb)})")
        by_key = {}
        for t in tmdb:
            for name in (t["title"], t["orig"]):
                k = norm_key(name)
                if k:
                    by_key.setdefault(k, t)
        for k, rec in records.items():
            t = by_key.get(k)
            if not t:
                continue
            rec["tmdb"] = t
            if not rec.get("syn") and t.get("overview"):
                rec["syn"] = t["overview"]
            if not rec.get("img") and t.get("poster"):
                rec["img"] = t["poster"]
            if not rec.get("date") and t.get("date"):
                rec["date"] = t["date"]
            if not rec.get("lang") and t.get("lang"):
                rec["lang"] = t["lang"]
    except Exception as exc:  # noqa: BLE001
        fails.append(f"tmdb — {type(exc).__name__}")
        print(f"   !! tmdb: {exc}", file=sys.stderr)

    if not records:
        raise SystemExit("!! لا مصدر نجح — الملف السابق يبقى كما هو")

    # 4) دمج السجلات مع العناصر الموثقة
    chain_ok = any(x.startswith(("muvi:", "vox:")) for x in ok)
    items = []
    used_ids = {it.get("id") for it in old.get("items") or [] if it.get("id")}
    matched_old = set()

    def make_item(k: str, rec: dict) -> dict:
        prev = existing.get(k) or {}
        if prev:
            matched_old.add(id(prev))
        prev_ar = prev.get("t") if re.search(r"[\u0600-\u06FF]", str(prev.get("t") or "")) else ""
        title = prev_ar or rec.get("ar_title") or (rec["tmdb"] or {}).get("title") or rec["title"]
        en = prev.get("en") or rec["en"] or rec["title"]
        date = rec.get("date") or prev.get("date", "")
        if date:
            st = "now" if date <= today else "soon"
        elif prev.get("st"):
            st = prev["st"]
        else:
            st = "now" if rec.get("kind") == "SHOWING_NOW" else "soon"
        chains = set(prev.get("c") or []) | set(rec["chains"])
        urls = {**(prev.get("u") or {}), **{kk: vv for kk, vv in rec["urls"].items() if vv}}
        sid = prev.get("id")
        if not sid:
            base = slugify(en or title)
            sid = base
            n = 2
            while sid in used_ids:
                sid = f"{base}-{n}"
                n += 1
        used_ids.add(sid)
        short = rec.get("dur") or prev.get("dur", "")
        long = rec.get("dur2") or prev.get("dur2", "")
        return {
            "id": sid,
            "t": title,
            "en": en,
            "y": int(date[:4]) if date else prev.get("y") or 0,
            "g": prev.get("g") or rec.get("genres") or [],
            "r": prev.get("r") or rec.get("rating") or "",
            "lang": prev.get("lang") or rec.get("lang") or "",
            "st": st,
            "date": date,
            "c": [c for c in ("vox", "muvi", "scene", "empire") if c in chains],
            "u": urls,
            "syn": prev.get("syn") or rec.get("syn") or "",
            "dur": short,
            "dur2": long,
            "img": prev.get("img") or rec.get("img") or ((rec.get("tmdb") or {}).get("poster") or ""),
            "type": prev.get("type") or "film",
            "_o": 0,
        }

    for k, rec in records.items():
        items.append(make_item(k, rec))

    # عناوين موثقة سابقة: القادمة بتاريخ مستقبلي تبقى، والمعروضة تُسقط إذا أكدت السلاسل خروجها
    for k, prev in existing.items():
        if id(prev) in matched_old:
            continue
        if prev.get("st") == "soon" and (prev.get("date") or "") >= today:
            items.append({**prev, "_o": 0})
        elif not chain_ok:
            items.append({**prev, "_o": 0})

    # حارس أخير ضد تكرار نفس الفيلم بتهجئتين
    uniq = []
    for x in items:
        k = norm_key(x.get("en") or x.get("t") or "")
        twin = next((u for u in uniq if norm_key(u.get("en") or u.get("t") or "") == k
                     or same_movie(k, norm_key(u.get("en") or u.get("t") or ""))), None)
        if twin:
            twin["c"] = [c for c in ("vox", "muvi", "scene", "empire")
                          if c in set(twin.get("c") or []) | set(x.get("c") or [])]
            for cid, url in (x.get("u") or {}).items():
                twin.setdefault("u", {}).setdefault(cid, url)
            for fld in ("img", "syn", "date", "r", "lang", "dur", "dur2"):
                if not twin.get(fld) and x.get(fld):
                    twin[fld] = x[fld]
            continue
        uniq.append(x)
    items = uniq

    # ترتيب: المعروض أولًا (الأحدث إصدارًا)، ثم القادم بتاريخ أقرب
    now_items = [x for x in items if x.get("st") == "now"]
    soon_items = [x for x in items if x.get("st") != "now"]
    now_items.sort(key=lambda x: (x.get("date") or ""), reverse=True)
    soon_items.sort(key=lambda x: (x.get("date") or "9999-99-99"))
    items = now_items + soon_items
    for i, x in enumerate(items):
        x["_o"] = i

    genres = old.get("genres") or []
    for x in items:
        for g in x.get("g") or []:
            if g not in genres:
                genres.append(g)

    now = datetime.now(RIYADH).replace(microsecond=0)
    stamp = f"{now.day} {MONTHS_AR[now.month - 1]} {now.year} · تحقق {now.strftime('%H:%M')} (الرياض)"
    sources = " + ".join(ok)
    if fails:
        sources += " · تعذّر: " + ", ".join(fails)

    data = {
        "updated": stamp,
        "updatedAt": now.isoformat(),
        "updatedDate": now.strftime("%Y-%m-%d"),
        "updatedTime": now.strftime("%H:%M"),
        "updatedTs": int(now.timestamp()),
        "source": sources,
        "chains": old.get("chains") or {
            "vox": "VOX Cinemas", "muvi": "muvi Cinemas",
            "scene": "Scene Cinemas", "empire": "Empire Cinemas",
        },
        "genres": genres,
        "items": items,
        "voxLinks": old.get("voxLinks") or "https://ksa.voxcinemas.com/movies/<slug>",
    }
    return data


def main() -> int:
    try:
        data = build()
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"!! box office: {type(exc).__name__}: {exc} — الملف السابق يبقى", file=sys.stderr)
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    txt = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    before = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
    # الحقول الزمنية تتغير كل دورة؛ نقارن المحتوى بلا طابع الوقت لتفادي كوميتات فارغة
    def strip_stamp(o):
        return {k: v for k, v in o.items()
                if k not in ("updated", "updatedAt", "updatedDate", "updatedTime", "updatedTs", "source")}
    if before:
        try:
            same = strip_stamp(json.loads(before)) == strip_stamp(data)
        except Exception:  # noqa: BLE001
            same = False
        if same:
            print(f"box-office: لا تغيير في القوائم · {len(data['items'])} عنوانًا · {data['updated']}")
            return 0
    OUT.write_text(txt, encoding="utf-8")
    now_n = sum(1 for x in data["items"] if x.get("st") == "now")
    soon_n = len(data["items"]) - now_n
    print(f"box-office: {len(data['items'])} عنوانًا ({now_n} يُعرض الآن · {soon_n} قريبًا) · {data['updated']}")
    print(f"   · المصادر: {data['source']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
