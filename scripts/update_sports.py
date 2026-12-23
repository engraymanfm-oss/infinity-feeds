#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""أخبار الرياضة العربية لـ infinity-feeds — تُحدَّث كل 15 دقيقة.

المصادر:
  • يلاكورة (yallakora.com) — الصفحة الرئيسية عبر r.jina.ai (الموقع محمي بـ Cloudflare أمام الطلبات المباشرة).
  • سبورت 360 عربية — RSS رسمي: https://arabic.sport360.com/rss
  • جريدة المنتخب — RSS رسمي: https://www.almountakhab.com/feed
  • Google News رياضة عربية (كووورة · في الجول · يلا كورة · beIN Sports · سبورت 360) — احتياط واسع التغطية.

المخرج: data/sports.json

    {"updated": "23/12 22:40 بتوقيت الرياض",
     "src": "يلاكورة + سبورت 360 عربية + المنتخب + Google News رياضة",
     "items": [{"t": عنوان, "l": رابط, "s": المصدر, "img": صورة, "dsc": وصف قصير,
                "at": نص النشر, "p": epoch ms, "c": التصنيف}]}

المبدأ: كل عنوان ورابط وصورة من المصدر نفسه؛ لا اختراع لأي خبر.
"""
from __future__ import annotations

import html as htmllib
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "sports.json"

RIYADH = timezone(timedelta(hours=3))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36")

YALLA_HOME = "https://www.yallakora.com/"
YALLA_SRC = "يلاكورة"
RSS_SOURCES = [
    ("سبورت 360 عربية", "https://arabic.sport360.com/rss"),
    ("المنتخب", "https://www.almountakhab.com/feed"),
]
GOOGLE_SPORTS = (
    "https://news.google.com/rss/search?hl=ar&gl=SA&ceid=SA:ar&q="
    + urllib.parse.quote("(كرة القدم OR مباراة OR الدوري OR رياضة) "
                         "(site:kooora.com OR site:filgoal.com OR site:yallakora.com "
                         "OR site:beinsports.com OR site:arabic.sport360.com) when:2d")
)

MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

MAX_ITEMS = 80
MAX_GOOGLE = 30


def fetch(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept-Language": "ar,en;q=0.8",
        "Accept": "application/rss+xml, application/xml, text/xml, text/plain, */*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def clean_text(s: str) -> str:
    s = htmllib.unescape(s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def norm_title(t: str) -> str:
    t = clean_text(t)
    t = re.sub(r"[\u064B-\u065F\u0670\u0640]", "", t)
    t = t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي")
    return re.sub(r"\s+", " ", t).strip().lower()


# ───────────────────────────── يلا كورة (الصفحة الرئيسية)
YALLA_LINE_RE = re.compile(
    r"\[!\[Image\s+\d+\]\(([^)]+)\)\s+(.+?)\]\((https://www\.yallakora\.com/[^)]*/news/\d+/[^)]+)\)"
)
YALLA_DATE_TAIL = re.compile(r"\s+\d{1,2}\s+[\u0600-\u06FF]+\s+\d{4}(\s+\d{1,2}:\d{2}\s*[صم]?)?\s*$")
YALLA_CAT_RE = re.compile(r"^\*?\s*\[([^\]]{2,30})\]\(https://www\.yallakora\.com/tour/[^)]*#Label\)")


def parse_ar_dt(text: str, fallback: datetime) -> tuple[int, str]:
    """يحوّل «23 ديسمبر 2026 07:37 م» (أو التاريخ وحده) إلى (epoch ms، نص العرض)."""
    m = re.search(r"(\d{1,2})\s+([\u0600-\u06FF]+)\s+(\d{4})(?:\s+(\d{1,2}):(\d{2})\s*([صم])?)?", text)
    if not m:
        return int(fallback.timestamp() * 1000), clean_text(text)[:40]
    day, mon_name, year, hh, mm, ampm = m.groups()
    month = next((i + 1 for i, nm in enumerate(MONTHS_AR) if nm == mon_name), None)
    if month is None:
        return int(fallback.timestamp() * 1000), clean_text(text)[:40]
    h = int(hh) % 12 if hh else 0
    if ampm and ampm.strip() == "م":
        h += 12
    try:
        dt = datetime(int(year), month, int(day), h, int(mm or 0), tzinfo=RIYADH)
        return int(dt.timestamp() * 1000), dt.strftime("%d/%m %H:%M") if hh else dt.strftime("%d/%m")
    except ValueError:
        return int(fallback.timestamp() * 1000), clean_text(text)[:40]


def yallakora_items() -> list[dict]:
    print("· يلا كورة …")
    try:
        md = fetch("https://r.jina.ai/" + YALLA_HOME, timeout=70).decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        print("  !! يلا كورة: %s" % exc, file=sys.stderr)
        return []
    out: list[dict] = []
    seen: set[str] = set()
    now = datetime.now(RIYADH)
    order = 0
    for raw in md.splitlines():
        line = raw.strip()
        if "yallakora.com/" not in line or "/news/" not in line:
            continue
        m = YALLA_LINE_RE.search(line)
        if not m:
            continue
        img, inner, link = m.group(1).strip(), clean_text(m.group(2)), m.group(3).strip()
        if not inner:
            continue
        title = YALLA_DATE_TAIL.sub("", inner).strip()
        tail = inner[len(title):].strip()
        if len(title) < 8:
            continue
        key = norm_title(title)
        if key in seen:
            continue
        seen.add(key)
        cat_m = YALLA_CAT_RE.match(line)
        cat = cat_m.group(1).strip() if cat_m else "كرة القدم"
        # رابط أنظف بلا مرساة #HP_*
        link = link.split("#")[0]
        p, at = parse_ar_dt(tail, now)
        if not tail or len(at) <= 5:  # تاريخ بلا ساعة — نرتبه حسب موضعه في الصفحة
            p = int(now.timestamp() * 1000) - order * 90_000
            if not at:
                at = now.strftime("%d/%m %H:%M")
        order += 1
        out.append({
            "t": title, "l": link, "s": YALLA_SRC, "img": img, "dsc": "",
            "at": at, "p": p, "c": cat,
        })
    print("  · يلا كورة %d خبرًا" % len(out))
    return out


# ───────────────────────────── RSS
def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1].lower()


def rss_items(url: str, source: str, timeout: int = 30) -> list[dict]:
    print("· %s …" % source)
    try:
        raw = fetch(url, timeout=timeout).decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        print("  !! %s: %s" % (source, exc), file=sys.stderr)
        return []
    raw = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", raw)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        print("  !! %s XML: %s" % (source, exc), file=sys.stderr)
        return []
    items: list[dict] = []
    for node in root.iter():
        if strip_ns(node.tag) not in ("item", "entry"):
            continue
        fields: dict[str, str] = {}
        for ch in node:
            name = strip_ns(ch.tag)
            if name == "link" and not fields.get("link"):
                fields["link"] = (ch.text or "").strip() or ch.attrib.get("href", "").strip()
            elif name in ("title", "description", "summary", "content", "pubdate", "updated", "published", "source"):
                fields.setdefault(name, (ch.text or "").strip())
            elif name in ("content", "thumbnail"):
                u = ch.attrib.get("url") or ""
                if u:
                    fields.setdefault("img", u)
            elif name == "enclosure":
                u = ch.attrib.get("url") or ""
                if u and not fields.get("img"):
                    fields["img"] = u
            elif name == "link" and ch.attrib.get("rel") == "enclosure":
                fields["img"] = ch.attrib.get("href", "")
        title = clean_text(fields.get("title", ""))
        link = fields.get("link", "").strip()
        if len(title) < 8 or not link:
            continue
        desc = clean_text(fields.get("description") or fields.get("summary") or fields.get("content") or "")
        img = fields.get("img", "")
        if not img:
            mi = re.search(r'<img[^>]+src=["\']([^"\']+)', fields.get("description", "") + fields.get("content", ""))
            if mi:
                img = htmllib.unescape(mi.group(1))
        if not img:
            img = ""
        # وقت النشر
        p, at = 0, ""
        dt_str = fields.get("pubdate") or fields.get("published") or fields.get("updated") or ""
        dt: datetime | None = None
        if dt_str:
            try:
                dt = parsedate_to_datetime(dt_str)
            except Exception:  # noqa: BLE001
                try:
                    dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
                except Exception:  # noqa: BLE001
                    dt = None
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            dt = dt.astimezone(RIYADH)
            p = int(dt.timestamp() * 1000)
            at = dt.strftime("%d/%m %H:%M")
        # مصدر Google News داخل وسم <source>
        real_src = clean_text(fields.get("source", "")) or source
        if source == "Google News":
            # عنوان Google News غالبًا "العنوان - المصدر"
            for suf in (" - " + real_src, " – " + real_src):
                if title.endswith(suf):
                    title = title[: -len(suf)].strip()
        items.append({
            "t": title, "l": link, "s": real_src or source, "img": img,
            "dsc": desc[:220], "at": at, "p": p, "c": "كرة القدم" if "رياضة" not in source else "رياضة",
        })
    print("  · %s %d خبرًا" % (source, len(items)))
    return items


def main() -> int:
    dry = "--dry" in sys.argv
    now = datetime.now(RIYADH)

    collected: list[dict] = []
    collected += yallakora_items()
    for name, url in RSS_SOURCES:
        collected += rss_items(url, name)
    google = rss_items(GOOGLE_SPORTS, "Google News")
    google.sort(key=lambda x: x.get("p") or 0, reverse=True)
    collected += google[:MAX_GOOGLE]

    # دمج بلا تكرار — نُبقي النسخة الأغنى (بصورة/وصف)
    merged: dict[str, dict] = {}
    for it in collected:
        key = norm_title(it["t"])
        if not key:
            continue
        cur = merged.get(key)
        if cur is None:
            merged[key] = it
            continue
        if (not cur.get("img") and it.get("img")) or (not cur.get("dsc") and it.get("dsc")):
            if it.get("img") and not cur.get("img"):
                cur["img"] = it["img"]
            if it.get("dsc") and not cur.get("dsc"):
                cur["dsc"] = it["dsc"]
            if it.get("p", 0) and not cur.get("p", 0):
                cur["p"], cur["at"] = it["p"], it["at"]

    items = list(merged.values())
    items.sort(key=lambda x: x.get("p") or 0, reverse=True)
    # يلا كورة قد لا تحمل توقيتًا في بعض العناصر — نُبقي ترتيبها الطبيعي أعلى القائمة عند التساوي
    items = items[:MAX_ITEMS]

    out = {
        "updated": now.strftime("%d/%m %H:%M") + " بتوقيت الرياض",
        "src": "يلاكورة + سبورت 360 عربية + المنتخب + Google News رياضة",
        "items": items,
    }
    if dry:
        print(json.dumps(out, ensure_ascii=False)[:1500])
    else:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        txt = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
        old = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        OUT.write_text(txt, encoding="utf-8")
        print("✓ sports.json: %d خبرًا — %s" % (len(items), "تغيّر" if old != txt else "لا تغيير"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
