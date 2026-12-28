#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fetch_posters.py — سحب البوسترات الرسمية الحقيقية يوميًا (بلا مفاتيح مدفوعة).

  • الأنمي: AniList GraphQL العام (بلا مفتاح) → غلاف extraLarge الرسمي (نفس حقل i في anime-top30).
  • الألعاب: Steam Store العام (بلا مفتاح) → بوستر المكتبة library_600x900 الرسمي
              (وبدائله header.jpg ثم capsule_616x353 ثم header_image من appdetails).
  • الأفلام: TMDB (يحتاج سرّ TMDB_API_KEY في المستودع). إن لم يوجد المفتاح تُتخطّى الأفلام
              برسالة واضحة — لا تُختلق بوسترات أفلام أبدًا.

قواعد السلامة (2026-12-27):
  - بلا تكرار: مفتاح فريد لكل مصدر (AniList id · Steam appid · TMDB id)، ويُستبعد ما هو
    موجود أصلًا في كتالوجات data/ وما سبق نشره في data/posters.json نفسه.
  - كل رابط بوستر يُفحَص فعليًا (HTTP 200 + Content-Type: image/*) قبل قبوله.
  - لا يُطبع أي سرّ ولا رابط يحتوي مفتاحًا (TMDB) في السجلات.
  - مكتبة بايثون القياسية فقط (Python 3.11 في GitHub Actions).

الاستعمال:
  python3 scripts/fetch_posters.py                      # يومي: 200 لكل مصدر → data/posters.json
  python3 scripts/fetch_posters.py --limit 15 --out /tmp/preview.json   # اختبار صغير مُتحقَّق
  python3 scripts/fetch_posters.py --limit 200 --dry-run --no-verify    # عدّ فقط بلا كتابة
"""
from __future__ import annotations

import argparse
import html as html_mod
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
OUT_DEFAULT = os.path.join(DATA, "posters.json")

UA = ("InfinityFeeds-Posters/1.0 "
      "(https://github.com/engraymanfm-oss/infinity-feeds)")
BROWSER_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
RIYADH = timezone(timedelta(hours=3))

ANILIST_URL = "https://graphql.anilist.co"
STEAM_SEARCH = ("https://store.steampowered.com/search/results/?query&start={start}"
                "&count=100&filter=topsellers&infinite=1&cc=US&l=english")
STEAM_FEATURED = "https://store.steampowered.com/api/featuredcategories?cc=US&l=english"
STEAM_APPDETAILS = "https://store.steampowered.com/api/appdetails?appids={appid}&cc=US&l=english&filters=basic"
STEAM_CDN = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{appid}/{name}"
STEAM_APP_PAGE = "https://store.steampowered.com/app/{appid}/"
TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p/w500"
TMDB_WEB = "https://www.themoviedb.org/movie/{id}"


# ---------------------------------------------------------------- أدوات عامة

def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def norm(s: str) -> str:
    """تطبيع العنوان للمقارنة: حروف صغيرة، بلا تشكيل/رموز، مسافات واحدة."""
    s = unicodedata.normalize("NFKC", s or "").lower().strip()
    s = re.sub(r"[^\w\u0600-\u06FF]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def tkey(title: str, year) -> str:
    return "%s|%s" % (norm(title), int(year) if str(year or "").isdigit() else 0)


def http_get(url: str, *, data: bytes | None = None, headers: dict | None = None,
             timeout: int = 30, method: str | None = None, retries: int = 4):
    """يرجع (status, headers, body). لا يطبع الرابط أبدًا (قد يحمل مفتاح TMDB)."""
    h = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        h.update(headers)
    last = (0, {}, b"")
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=h, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            last = (e.code, dict(e.headers or {}), e.read()[:400] if e.fp else b"")
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                wait = 5 * (attempt + 1)
                ra = (e.headers or {}).get("Retry-After")
                if ra and str(ra).isdigit():
                    wait = max(wait, min(int(ra), 60))
                time.sleep(wait)
                continue
            return last
        except Exception as e:  # noqa: BLE001 — شبكة/مهلة: لا نطبع عنوان URL
            last = (0, {}, type(e).__name__.encode())
            if attempt < retries - 1:
                time.sleep(3 * (attempt + 1))
    return last


def http_json(url: str, *, data: dict | None = None, headers: dict | None = None,
              timeout: int = 30, retries: int = 4):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    h = {"Accept": "application/json"}
    if data is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    st, _hd, raw = http_get(url, data=body, headers=h, timeout=timeout, retries=retries)
    if st != 200:
        return st, None
    try:
        return st, json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return st, None


def verify_image(url: str, timeout: int = 20):
    """يتأكد أن الرابط صورة حقيقية: HTTP 200 (أو 206) وContent-Type يبدأ بـ image/."""
    if not url or not url.startswith("https://"):
        return False, 0, ""
    st, hd, _ = http_get(url, method="HEAD", timeout=timeout, retries=2)
    ct = str(hd.get("Content-Type") or hd.get("content-type") or "").lower()
    if st in (200, 206) and ct.startswith("image/"):
        return True, st, ct
    # بعض الخوادم ترفض HEAD — جرّب أول بايت فقط
    st2, hd2, _ = http_get(url, headers={"Range": "bytes=0-0"}, timeout=timeout, retries=1)
    ct2 = str(hd2.get("Content-Type") or hd2.get("content-type") or "").lower()
    if st2 in (200, 206) and ct2.startswith("image/"):
        return True, st2, ct2
    return False, st2 or st, ct2 or ct


def load_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


# ---------------------------------------------------------------- المستودع (المكرر الموجود)

def load_existing(root: str) -> dict:
    """مفاتيح ما هو موجود أصلًا في الكتالوجات + مجمّع البوسترات السابق."""
    data = os.path.join(root, "data")
    cat = {"anime_ids": set(), "anime_keys": set(), "movie_ids": set(), "movie_keys": set(),
           "game_names": set(), "pool": {"anime": set(), "games": set(), "movies": set()}}

    an = load_json(os.path.join(data, "anime-top30.json"), {})
    for g in (an.get("genres") or {}).values():
        for it in (g.get("items") or []):
            m = re.search(r"/anime/(\d+)", it.get("u", ""))
            if m:
                cat["anime_ids"].add(int(m.group(1)))
            if it.get("t"):
                cat["anime_keys"].add(tkey(it["t"], it.get("y")))
    anc = load_json(os.path.join(data, "anime-catalog.json"), {})
    for part in ("recent", "upcoming"):
        for it in (anc.get(part) or []):
            t = ((it.get("t") or {}).get("romaji") or (it.get("t") or {}).get("english") or "")
            m = re.search(r"/anime/(\d+)", it.get("u", ""))
            if m:
                cat["anime_ids"].add(int(m.group(1)))
            if t:
                cat["anime_keys"].add(tkey(t, (it.get("d") or {}).get("year")))

    mv = load_json(os.path.join(data, "movies-top30.json"), {})
    for g in (mv.get("genres") or {}).values():
        for it in (g.get("items") or []):
            if it.get("id"):
                cat["movie_ids"].add(str(it["id"]).lower())
            if it.get("t"):
                cat["movie_keys"].add(tkey(it["t"], it.get("y")))
    box = load_json(os.path.join(data, "box-office.json"), {})
    for it in (box.get("items") or []):
        if it.get("en"):
            cat["movie_keys"].add(tkey(it["en"], it.get("y")))
        if it.get("t"):
            cat["movie_keys"].add(tkey(it["t"], it.get("y")))

    ag = load_json(os.path.join(data, "android-games.json"), [])
    for it in ag if isinstance(ag, list) else []:
        if it.get("n"):
            cat["game_names"].add(norm(it["n"]))
    ap = load_json(os.path.join(data, "apps-platforms.json"), {})
    for p in (ap.get("platforms") or []):
        for s in (p.get("subs") or []):
            for it in (s.get("items") or []):
                if it.get("n"):
                    cat["game_names"].add(norm(it["n"]))

    prev = load_json(os.path.join(data, "posters.json"), {})
    for sec in ("anime", "games", "movies"):
        for it in (((prev.get("sources") or {}).get(sec) or {}).get("items") or []):
            if it.get("id") is not None:
                cat["pool"][sec].add(str(it["id"]))
            if it.get("i"):
                cat["pool"][sec].add("url:" + it["i"])
    return cat


# ---------------------------------------------------------------- الأنمي (AniList)

ANILIST_QUERY = """
query($page:Int!,$perPage:Int!){
  Page(page:$page,perPage:$perPage){
    pageInfo{hasNextPage currentPage}
    media(type:ANIME,sort:POPULARITY_DESC,isAdult:false){
      id idMal
      title{romaji english native}
      coverImage{extraLarge large}
      siteUrl genres seasonYear format episodes averageScore isAdult
    }
  }
}
"""


def fetch_anime(limit: int, existing: dict, *, verify: bool, max_pages: int, per_page: int = 50):
    items, seen_ids, seen_urls = [], set(), set()
    scanned = 0
    skipped_existing = 0
    failed_verify = 0
    page = 1
    while len(items) < limit and page <= max_pages:
        st, d = http_json(ANILIST_URL, data={"query": ANILIST_QUERY,
                                             "variables": {"page": page, "perPage": per_page}},
                          timeout=35)
        if st != 200 or not d or not (d.get("data") or {}).get("Page"):
            log("  ! AniList page %d: HTTP %s" % (page, st))
            break
        pg = d["data"]["Page"]
        media = pg.get("media") or []
        if not media:
            break
        for m in media:
            mid = int(m.get("id") or 0)
            if not mid:
                continue
            scanned += 1
            if mid in seen_ids or mid in existing["anime_ids"]:
                skipped_existing += 1
                continue
            tit = m.get("title") or {}
            romaji = (tit.get("romaji") or "").strip()
            eng = (tit.get("english") or "").strip()
            year = m.get("seasonYear")
            if not romaji and not eng:
                skipped_existing += 1
                continue
            if tkey(romaji or eng, year) in existing["anime_keys"]:
                skipped_existing += 1
                continue
            cv = m.get("coverImage") or {}
            candidates = [u for u in (cv.get("extraLarge"), cv.get("large")) if u]
            poster, status = "", 0
            if verify:
                for u in candidates:
                    ok, code, _ct = verify_image(u)
                    if ok:
                        poster, status = u, code
                        break
                if not poster:
                    failed_verify += 1
                    continue
            else:
                poster = candidates[0] if candidates else ""
            if not poster or poster in seen_urls or ("url:" + poster) in existing["pool"]["anime"]:
                continue
            seen_ids.add(mid)
            seen_urls.add(poster)
            items.append({
                "id": mid,
                "t": romaji or eng,
                "e": eng,
                "y": year if isinstance(year, int) else 0,
                "f": m.get("format") or "",
                "ep": int(m.get("episodes") or 0),
                "sc": int(m.get("averageScore") or 0),
                "u": m.get("siteUrl") or ("https://anilist.co/anime/%d" % mid),
                "i": poster,
                "g": m.get("genres") or [],
                "adult": bool(m.get("isAdult")),
            })
            if len(items) >= limit:
                break
        if not (pg.get("pageInfo") or {}).get("hasNextPage"):
            break
        page += 1
        time.sleep(1.2)  # حد AniList الحالي: 30 طلبًا/دقيقة
    return {"items": items, "scanned": scanned, "skipped_existing": skipped_existing,
            "failed_verify": failed_verify, "pages": page}


# ---------------------------------------------------------------- الألعاب (Steam)

STEAM_BLOCK = re.compile(
    r'<a href="([^"]+)"\s+data-ds-appid="(\d+)".*?<div class="search_capsule"><img src="([^"]+)".*?'
    r'<span class="title">(.*?)</span>', re.S)


def steam_candidates(max_pages: int):
    """أكثر 100×max_pages مبيعًا + شرائح Steam الرسمية (جديد/عروض/قادم)."""
    out, seen = [], set()
    for p in range(max_pages):
        st, _hd, raw = http_get(STEAM_SEARCH.format(start=p * 100), headers={"User-Agent": BROWSER_UA})
        if st != 200:
            log("  ! Steam top sellers page %d: HTTP %s" % (p + 1, st))
            break
        try:
            d = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            break
        blocks = STEAM_BLOCK.findall(d.get("results_html") or "")
        if not blocks:
            break
        for href, aid, cap, name in blocks:
            aid = int(aid)
            if aid in seen:
                continue
            seen.add(aid)
            out.append({"id": aid, "n": html_mod.unescape(name).strip(),
                        "page": html_mod.unescape(href), "cap": html_mod.unescape(cap)})
    # شرائح رسمية إضافية: إصدارات جديدة (30) · عروض · الأكثر مبيعًا · قادم قريبًا
    st, d = http_json(STEAM_FEATURED, timeout=30)
    if st == 200 and d:
        for cat in ("top_sellers", "new_releases", "specials", "coming_soon"):
            for it in ((d.get(cat) or {}).get("items") or []):
                aid = int(it.get("id") or 0)
                if not aid or aid in seen:
                    continue
                seen.add(aid)
                out.append({"id": aid, "n": (it.get("name") or "").strip(),
                            "header": it.get("header_image") or "",
                            "cap": it.get("large_capsule_image") or it.get("small_capsule_image") or ""})
    return out


def steam_poster(appid: int, cand: dict, verify: bool, cache: dict):
    """يرجع (poster_url, header_url, status). يجرّب البوستر الرسمي ثم بدائله."""
    urls = [
        STEAM_CDN.format(appid=appid, name="library_600x900.jpg"),
        STEAM_CDN.format(appid=appid, name="header.jpg"),
        STEAM_CDN.format(appid=appid, name="capsule_616x353.jpg"),
    ]
    extra = []
    for u in (cand.get("header"), cand.get("cap")):
        if u and u not in urls:
            extra.append(u)
    for u in urls:
        if not verify:
            return u, (extra[0] if extra else ""), 0
        ok, code, _ct = verify_image(u)
        if ok:
            hdr = ""
            for hu in ([STEAM_CDN.format(appid=appid, name="header.jpg")] + extra):
                if hu == u:
                    hdr = hu
                    break
                okh, _c, _ = verify_image(hu)
                if okh:
                    hdr = hu
                    break
            return u, hdr, code
    # بديل أخير: appdetails (header_image/capsule_image بمسارها الرسمي) — لعدد صغير فقط
    if appid not in cache:
        st, d = http_json(STEAM_APPDETAILS.format(appid=appid), timeout=25, retries=2)
        dd = None
        if st == 200 and d and d.get(str(appid), {}).get("success"):
            dd = d[str(appid)].get("data") or {}
        cache[appid] = dd or {}
        time.sleep(1.4)  # حد appdetails: 200 طلب/5 دقائق
    dd = cache[appid]
    for u in (dd.get("header_image"), dd.get("capsule_image"), cand.get("cap"), cand.get("header")):
        if not u:
            continue
        if not verify:
            return u, "", 0
        ok, code, _ct = verify_image(u)
        if ok:
            return u, (dd.get("header_image") or ""), code
    return "", "", 0


def fetch_games(limit: int, existing: dict, *, verify: bool, max_pages: int):
    cands = steam_candidates(max_pages)
    items, seen_ids, seen_names, seen_urls = [], set(), set(), set()
    skipped_existing = failed_verify = processed = 0
    cache: dict = {}
    for c in cands:
        if len(items) >= limit:
            break
        processed += 1
        aid = c["id"]
        name = c["n"]
        if not name or aid in seen_ids:
            continue
        nn = norm(name)
        if nn in seen_names or ("url:" + STEAM_APP_PAGE.format(appid=aid)) in existing["pool"]["games"]:
            continue
        if nn in existing["game_names"] or str(aid) in existing["pool"]["games"]:
            skipped_existing += 1
            continue
        poster, header, code = steam_poster(aid, c, verify, cache)
        if not poster:
            failed_verify += 1
            continue
        if poster in seen_urls:
            continue
        seen_ids.add(aid)
        seen_names.add(nn)
        seen_urls.add(poster)
        items.append({
            "id": aid,
            "n": name,
            "i": poster,
            "h": header or "",
            "l": STEAM_APP_PAGE.format(appid=aid),
            "src": "Steam Store",
        })
    return {"items": items, "scanned": processed, "candidates": len(cands),
            "skipped_existing": skipped_existing, "failed_verify": failed_verify,
            "pages": max_pages}


# ---------------------------------------------------------------- الأفلام (TMDB — اختياري)

def fetch_movies(limit: int, existing: dict, *, verify: bool, max_pages: int):
    key = (os.environ.get("TMDB_API_KEY") or "").strip()
    if not key:
        return {"items": [], "skipped": True, "ok": False,
                "reason": "TMDB_API_KEY غير موجود في أسرار infinity-feeds — مفتاح TMDB المجاني يفتح بوسترات الأفلام الرسمية",
                "scanned": 0, "skipped_existing": 0, "failed_verify": 0, "pages": 0}
    out_lists = ["/trending/movie/week", "/movie/now_playing", "/movie/popular", "/movie/upcoming"]
    items, seen_ids, seen_urls = [], set(), set()
    scanned = skipped_existing = failed_verify = 0
    lists = out_lists[:1]
    page = 1
    last_st = 0
    while len(items) < limit and page <= max_pages:
        path = lists[(page - 1) % len(lists)]
        q = urllib.parse.urlencode({"api_key": key, "language": "ar-SA", "region": "SA",
                                    "page": page})
        st, d = http_json(TMDB_API + path + "?" + q, timeout=30)
        last_st = st
        if st != 200 or not d:
            log("  ! TMDB %s page %d: HTTP %s" % (path, page, st))
            break
        for m in (d.get("results") or []):
            mid = int(m.get("id") or 0)
            if not mid:
                continue
            scanned += 1
            if mid in seen_ids or str(mid) in existing["pool"]["movies"]:
                continue
            title = (m.get("original_title") or m.get("title") or "").strip()
            year = (m.get("release_date") or "")[:4]
            if not title or not m.get("poster_path"):
                skipped_existing += 1
                continue
            if tkey(title, year) in existing["movie_keys"]:
                skipped_existing += 1
                continue
            poster = TMDB_IMG + m["poster_path"]
            if verify:
                ok, _code, _ct = verify_image(poster)
                if not ok:
                    failed_verify += 1
                    continue
            if poster in seen_urls:
                continue
            seen_ids.add(mid)
            seen_urls.add(poster)
            items.append({
                "id": mid,
                "src": "tmdb",
                "t": title,
                "a": (m.get("title") or "").strip(),
                "y": int(year) if year.isdigit() else 0,
                "r": round(float(m.get("vote_average") or 0), 1),
                "u": TMDB_WEB.format(id=mid),
                "i": poster,
                "g": m.get("genre_ids") or [],
            })
            if len(items) >= limit:
                break
        if page >= int(d.get("total_pages") or 1):
            break
        page += 1
    if not items and not scanned:
        return {"items": [], "scanned": 0, "skipped_existing": 0, "failed_verify": 0,
                "pages": 0, "ok": False,
                "reason": "TMDB_API_KEY موجود لكن الطلب فشل (HTTP %s) — تحقق من صلاحية المفتاح" % last_st}
    return {"items": items, "scanned": scanned, "skipped_existing": skipped_existing,
            "failed_verify": failed_verify, "pages": page, "ok": True}


# ---------------------------------------------------------------- التجميع

def merge_pool(prev_items: list, new_items: list, max_items: int):
    by_id = {}
    order = []
    for it in prev_items + new_items:
        k = str(it.get("id"))
        if k not in by_id:
            order.append(k)
        by_id[k] = it
    merged = [by_id[k] for k in order]
    if max_items and len(merged) > max_items:
        merged = merged[-max_items:]
    return merged


def main():
    ap = argparse.ArgumentParser(description="سحب البوسترات الرسمية (AniList · Steam · TMDB)")
    ap.add_argument("--limit", type=int, default=200, help="الحد الأقصى لكل مصدر (افتراضي 200)")
    ap.add_argument("--sections", default="anime,games,movies",
                    help="أقسام مفصولة بفواصل: anime,games,movies")
    ap.add_argument("--out", default=OUT_DEFAULT, help="ملف الإخراج (افتراضي data/posters.json)")
    ap.add_argument("--dry-run", action="store_true", help="عدّ وتحقق بلا كتابة ملف")
    ap.add_argument("--no-verify", action="store_true", help="تخطي فحص HTTP/Content-Type للبوسترات")
    ap.add_argument("--anime-pages", type=int, default=40, help="أقصى صفحات AniList (50/صفحة)")
    ap.add_argument("--steam-pages", type=int, default=10, help="أقصى صفحات Steam (100/صفحة)")
    ap.add_argument("--tmdb-pages", type=int, default=10, help="أقصى صفحات TMDB")
    ap.add_argument("--max-items", type=int, default=3000, help="سقف العناصر المحفوظة لكل مصدر")
    ap.add_argument("--summary-out", default="", help="كتابة ملخص العدّ JSON لهذا المسار")
    args = ap.parse_args()

    sections = [s.strip() for s in args.sections.split(",") if s.strip()]
    verify = not args.no_verify
    existing = load_existing(ROOT)
    prev = load_json(args.out if os.path.exists(args.out) else os.path.join(DATA, "posters.json"), {})
    prev_sources = prev.get("sources") or {}
    now = datetime.now(timezone.utc)
    today = now.astimezone(RIYADH).strftime("%Y-%m-%d")

    summary = {"at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": args.limit,
               "verify": verify, "dry_run": args.dry_run, "sources": {}}
    out_sources = {}

    if "anime" in sections:
        log("== الأنمي · AniList GraphQL")
        r = fetch_anime(args.limit, existing, verify=verify, max_pages=args.anime_pages)
        for it in r["items"]:
            it["added"] = today
        summary["sources"]["anime"] = {k: v for k, v in r.items() if k != "items"}
        summary["sources"]["anime"]["found"] = len(r["items"])
        summary["sources"]["anime"]["sample"] = r["items"][:3]
        log("  سُحب: %d جديد · فُحص: %d · موجود مسبقًا: %d · فشل الفحص: %d"
            % (len(r["items"]), r["scanned"], r["skipped_existing"], r["failed_verify"]))
        out_sources["anime"] = {"src": "AniList GraphQL", "ok": True,
                                "items": merge_pool(((prev_sources.get("anime") or {}).get("items") or [])[:],
                                                    r["items"], 0)}
        if args.max_items and len(out_sources["anime"]["items"]) > args.max_items:
            out_sources["anime"]["items"] = out_sources["anime"]["items"][-args.max_items:]
        out_sources["anime"]["total"] = len(out_sources["anime"]["items"])
        out_sources["anime"]["added"] = len(r["items"])
        out_sources["anime"]["verified"] = sum(1 for it in r["items"] if it.get("i"))

    if "games" in sections:
        log("== الألعاب · Steam Store")
        r = fetch_games(args.limit, existing, verify=verify, max_pages=args.steam_pages)
        for it in r["items"]:
            it["added"] = today
        summary["sources"]["games"] = {k: v for k, v in r.items() if k != "items"}
        summary["sources"]["games"]["found"] = len(r["items"])
        summary["sources"]["games"]["sample"] = r["items"][:3]
        log("  سُحب: %d جديد · فُحص: %d · موجود مسبقًا: %d · فشل الفحص: %d"
            % (len(r["items"]), r["scanned"], r["skipped_existing"], r["failed_verify"]))
        out_sources["games"] = {"src": "Steam Store", "ok": True,
                                "items": merge_pool(((prev_sources.get("games") or {}).get("items") or [])[:],
                                                    r["items"], 0)}
        if args.max_items and len(out_sources["games"]["items"]) > args.max_items:
            out_sources["games"]["items"] = out_sources["games"]["items"][-args.max_items:]
        out_sources["games"]["total"] = len(out_sources["games"]["items"])
        out_sources["games"]["added"] = len(r["items"])
        out_sources["games"]["verified"] = sum(1 for it in r["items"] if it.get("i"))

    if "movies" in sections:
        log("== الأفلام · TMDB")
        r = fetch_movies(args.limit, existing, verify=verify, max_pages=args.tmdb_pages)
        if not r.get("ok"):
            log("  ⏭ " + r.get("reason", "TMDB غير متاح"))
        for it in r["items"]:
            it["added"] = today
        summary["sources"]["movies"] = {k: v for k, v in r.items() if k != "items"}
        summary["sources"]["movies"]["found"] = len(r["items"])
        if not r.get("ok"):
            out_sources["movies"] = {"src": "TMDB", "ok": False, "skipped": True,
                                     "reason": r.get("reason", "TMDB غير متاح"), "items": []}
        else:
            log("  سُحب: %d جديد · فُحص: %d · موجود مسبقًا: %d · فشل الفحص: %d"
                % (len(r["items"]), r["scanned"], r["skipped_existing"], r["failed_verify"]))
            out_sources["movies"] = {"src": "TMDB", "ok": True,
                                     "items": merge_pool(((prev_sources.get("movies") or {}).get("items") or [])[:],
                                                         r["items"], 0)}
            if args.max_items and len(out_sources["movies"]["items"]) > args.max_items:
                out_sources["movies"]["items"] = out_sources["movies"]["items"][-args.max_items:]
            out_sources["movies"]["total"] = len(out_sources["movies"]["items"])
            out_sources["movies"]["added"] = len(r["items"])
            out_sources["movies"]["verified"] = sum(1 for it in r["items"] if it.get("i"))

    # احتفظ بأقسام سابقة لم تُطلب في هذه الدورة
    for sec in ("anime", "games", "movies"):
        if sec not in out_sources and prev_sources.get(sec):
            out_sources[sec] = prev_sources[sec]

    doc = {
        "updated": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "updatedRiyadh": now.astimezone(RIYADH).strftime("%Y-%m-%d %H:%M"),
        "src": "AniList GraphQL · Steam Store · TMDB",
        "note": "بوسترات رسمية أصلية من المصادر مباشرة — بلا تكرار وكل رابط مُتحقَّق HTTP 200 image/*",
        "sources": out_sources,
    }

    added_total = sum(int((out_sources.get(s) or {}).get("added") or 0) for s in out_sources)
    log("== النتيجة: %d بوستر جديد · %s" % (added_total, "عدّ فقط (dry-run)" if args.dry_run else ("→ " + args.out)))
    if args.summary_out:
        with open(args.summary_out, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=1)
    if args.dry_run:
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, args.out)
    print("wrote %s (%d bytes) · added=%d" % (args.out, os.path.getsize(args.out), added_total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
