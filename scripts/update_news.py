#!/usr/bin/env python3
"""Infinity — auto news updater.

Runs server-side (GitHub Actions): fetches the same RSS feeds the page declares in
`const FEEDS`, then rewrites ONLY two data blocks inside index.html:

    const CURATED_AT="..."      (the time the data was refreshed, Riyadh time)
    const CURATED={...}         (curated, description-rich items used first)
    const SNAPSHOT={...}        (deeper per-feed snapshot used as offline fallback)

Everything else in index.html is left byte-identical: sections, layout, hand-curated
keys with no feed (barca, selfdev), and all logic.
No CORS proxies are used; the page then needs no network to show news.

Exit codes: 0 ok, 1 hard failure (index.html unreadable or every feed failed).
"""

from __future__ import annotations

import gzip
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "state.html"

sys.path.insert(0, str(Path(__file__).resolve().parent))
HERE = Path(__file__).resolve().parent
import translate_ar  # noqa: E402  — ترجمة العناوين والملخصات غير العربية إلى العربية
RIYADH = timezone(timedelta(hours=3))

MAX_CUR = 14       # items kept per key in CURATED (page shows 4-6 + ticker)
MAX_SNAP = 30      # items kept per key in SNAPSHOT (offline depth)
KEEP_DAYS = 1      # v19: الأخبار العامة تُحذف بعد 24 ساعة وتُستبدل بالأحدث (الأفلام والأنمي تمرّ من CUM_KEEP_DAYS)
DESC_MAX = 220     # characters of plain description kept per item

# التحديث التراكمي: هذه المصادر تغذّي الأنمي والأفلام (وشباك التذاكر)، فلا يُحذف
# منها قديم أبدًا — تُضاف الجديدة أولًا وتُكرَّر بحسب الرابط/العنوان فقط.
CUMULATIVE_KEYS = {"ANN", "MALN", "VARIETY"}
# v19: مفاتيح مصادر جديدة معلنة في index.html — تُنشأ عند أول تحديث
# ARGB: بطاقة «عاجل» في الرئيسية تقرأ CURATED فقط، وكانت فارغة بعد تعطل خلاصة أرقام
NEW_DECLARED_KEYS = {"ARNEW19", "ARTECH19", "ARGB"}
CUM_KEEP_DAYS = 3650      # عمليًا: بلا حد زمني
CUM_MAX_SNAP = 70         # ذاكرة أعمق للأرشيف التراكمي
MAX_OG = 60               # أقصى عدد صفحات تُفتح لاستخراج og:image في التشغيل الواحد
OG_LIMIT = 6              # صفحات لكل مصدر

# v40 · التحديث اليدوي لكل قسم: UPDATE_SECTION (أو --section) يقصر الدورة على قسم واحد
# كي يضغط زر القسم في الداشبورد فيُحدَّث ما يخصه فقط بسرعة، والدورة المجدولة تبقى all.
SECTIONS = ("all", "news", "ai", "apps_games", "boxoffice", "anime_movies", "football", "devices")
SECTION_FEEDS = {
    "news": {"AJ", "BBC", "F24", "RT", "SKY", "CNN", "ARG", "ARGW", "ARGB", "AIT", "VERGE",
             "ARNEW19", "ARTECH19", "ARTECH", "ARECON", "ARCARS", "AJEL", "ARAB", "MIDFEED",
             "GNKSA", "GNKSAE"},
    "ai": {"AIAR", "AIEN"},
    "apps_games": {"GAMES", "GAMESEN", "IGN"},
    "anime_movies": {"ANN", "MALN", "VARIETY", "ARCIN"},
    "football": {"BARCAFEED", "FOOTFEED", "ARSP"},
    "boxoffice": set(),
    "devices": set(),
}


def chosen_section() -> str:
    """القسم المطلوب من متغير البيئة UPDATE_SECTION أو --section، والافتراضي all."""
    val = (os.environ.get("UPDATE_SECTION") or "").strip().lower()
    argv = sys.argv[1:]
    for i, a in enumerate(argv):
        if a == "--section" and i + 1 < len(argv):
            val = argv[i + 1].strip().lower()
        elif a.startswith("--section="):
            val = a.split("=", 1)[1].strip().lower()
    return val if val in SECTIONS else "all"

# علامات v8: إن غابت لا نكتب على index.html حتى لا نكسر الواجهة
V8_MARKERS = ()   # infinity-feeds: state.html بلا واجهة — لا علامات v8
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36 InfinityBot/1.0 (+https://github.com/engraymanfm-oss/infinity-platform)")

FEED_LINE = re.compile(
    r"^\s*([A-Za-z0-9_]+)\s*:\s*\{u:'([^']+)',\s*v:\[([^\]]*)\],\s*n:'([^']*)'\}",
    re.M,
)
TAG_RE = re.compile(r"<[^>]*>")
IMG_RE = re.compile(r"<img[^>]+src=[\"'](https?://[^\"']+)[\"']", re.I)
WS_RE = re.compile(r"\s+")


def plain(raw: str) -> str:
    """HTML fragment -> single-line plain text (same intent as the page's plainText)."""
    if not raw:
        return ""
    s = TAG_RE.sub(" ", raw)
    s = unescape(s)
    s = TAG_RE.sub(" ", s)
    return WS_RE.sub(" ", s).strip()


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        "Accept-Language": "ar,en;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
        enc = (resp.headers.get("Content-Encoding") or "").lower()
    if enc == "gzip" or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def child_text(el: ET.Element, names: tuple[str, ...]) -> str:
    for ch in el:
        if local(ch.tag) in names:
            if local(ch.tag) == "link" and ch.get("href"):
                return ch.get("href") or ""
            return "".join(ch.itertext())
    return ""


def item_link(el: ET.Element) -> str:
    """The article URL: <link> first (many feeds put <guid> before it), then guid/id."""
    for wanted in ("link", ("guid", "id")):
        for ch in el:
            if local(ch.tag) in (wanted if isinstance(wanted, tuple) else (wanted,)):
                u = (ch.get("href") or "".join(ch.itertext())).strip()
                if u.startswith("http"):
                    return u
    return ""


def item_date(el: ET.Element) -> int:
    raw = child_text(el, ("pubdate", "published", "updated", "date", "dc:date"))
    raw = raw.strip()
    if not raw:
        return 0
    try:
        dt = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return 0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def force_https(u: str) -> str:
    """المنصة صفحة https: أي رابط وسائط http:// يُحجب في المتصفح، فيُرفَع إلى https."""
    u = (u or "").strip()
    return "https://" + u[7:] if u.lower().startswith("http://") else u


def item_image(el: ET.Element, desc: str) -> str:
    for ch in el:
        if local(ch.tag) in ("enclosure", "content", "thumbnail", "group"):
            u = ch.get("url") or ch.get("href") or ""
            if u.startswith("http"):
                return force_https(u)
            for sub in ch:
                u = sub.get("url") or ""
                if u.startswith("http"):
                    return force_https(u)
    m = IMG_RE.search(desc or "")
    return force_https(m.group(1)) if m else ""


def parse_feed(raw: bytes, source_name: str) -> list[dict]:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        txt = raw.decode("utf-8", "replace")
        txt = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", txt)
        root = ET.fromstring(txt)

    out: list[dict] = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        title = plain(child_text(el, ("title",)))[:300]
        link = item_link(el)
        desc_raw = child_text(el, ("description", "summary", "content", "encoded"))
        if not title or not link.startswith("http"):
            continue
        desc = plain(desc_raw)
        if len(desc) > DESC_MAX:
            desc = desc[: DESC_MAX - 1].rstrip() + "…"
        out.append({
            "t": title,
            "l": link,
            "s": source_name,
            "d": desc,
            "p": item_date(el),
            "img": item_image(el, desc_raw),
        })
    out.sort(key=lambda x: x["p"], reverse=True)
    return out


# ===== قواعد كل خلاصة: كل قسم من مصادره وبكلماته، بلا خلط ولا تكرار =====
# الخلاصات التي تحمل اسماً عربياً في العنوان «الخبر - الناشر» تُفصل ليظهر الناشر كمصدر.
GN_KEYS = {"GNKSA", "GNKSAE", "AIAR", "GAMES", "BARCAFEED", "FOOTFEED", "MIDFEED",
           "ARAB", "ARG", "ARGB", "ARGW", "ARTECH19"}

KEY_RULES: dict[str, dict] = {
    "GNKSA": {
        "must": ["السعودية", "المملكة", "الرياض", "جدة", "المدينة المنورة", "مكة", "الطائف", "أبها",
                 "جازان", "الدمام", "الخبر", "القصيم", "حائل", "تبوك", "نجران", "عسير", "الباحة",
                 "الجوف", "ينبع", "تاسي", "أرامكو", "مجلس الوزراء", "ولي العهد", "وزارة", "هيئة",
                 "أمانة", "المرور", "الدفاع المدني", "المسجد النبوي", "الحرم", "أم القرى", "واس",
                 "رؤية 2030", "نيوم", "القدية", "البحر الأحمر", "الشورى", "أمير منطقة"],
        "block": ["غزة", "إسرائيل", "أوكرانيا", "الحوثي", "السودان", "لبنان", "سوريا", "العراق",
                  "مصر", "تركيا", "أمريكا", "ترامب", "الاتحاد الأوروبي"],
    },
    "GNKSAE": {
        "must": ["تاسي", "السوق السعودي", "أرامكو", "سابك", "الراجحي", "البنك الأهلي", "رؤية 2030",
                 "صندوق الاستثمارات", "هيئة السوق المالية", "تداول", "ميزانية", "الناتج المحلي",
                 "التضخم", "الاقتصاد السعودي", "أرقام", "نيوم", "القدية", "الشركات السعودية", "السعودية"],
        "and": ["اقتصاد", "اقتصادي", "أسهم", "سوق", "نفط", "استثمار", "تمويل", "بنك", "ميزانية",
                "تضخم", "إيرادات", "أرباح", "ريال", "مؤشر", "شركة", "صادرات", "عقار", "مصرف", "اكتتاب"],
        "block": ["غزة", "إسرائيل", "مباراة", "الدوري", "أنمي", "فيلم"],
    },
    "AIAR": {"must": ["ذكاء اصطناعي", "الذكاء الاصطناعي", "ذكاء", "نموذج", "نماذج", "شات جي بي تي",
                      "جيميناي", "كلود", "أوبن", "أنثروبيك", "ديب مايند", "روبوت", "وكيل", "وكلاء",
                      "تعلم آلي", "AI", "GPT", "LLM", "OpenAI", "Anthropic", "Gemini", "Claude", "DeepMind"],
             "block": ["مباراة", "الدوري", "هدف", "مسلسل", "فيلم", "جريمة", "قضية", "محكمة", "سرقة"]},
    "AIEN": {"must": ["ai", "artificial intelligence", "openai", "anthropic", "model", "llm", "chatbot",
                      "machine learning", "gemini", "claude", "agent"]},
    "GAMES": {"must": ["لعبة", "ألعاب", "game", "PlayStation", "Xbox", "Nintendo", "Steam", "GTA", "DLC",
                       "كونسول", "بلايستيشن", "إكس بوكس", "نينتندو", "إصدار", "تحديث"],
              "block": ["مباراة", "الدوري", "أسهم", "نفط", "اقتصاد"]},
    "GAMESEN": {"must": ["game", "gaming", "playstation", "xbox", "nintendo", "steam", "dlc", "patch",
                         "console", "review", "demo", "release"]},
    "BARCAFEED": {"must": ["برشلونة", "بارسا", "barcelona", "لاماسيا", "فليك", "لامين", "ليفاندوفسكي",
                           "رافينيا", "أنسو", "تير شتيغن", "كوبارسي", "بيدري", "غافي", "دي يونغ",
                           "كافيناس", "أليماني", "ديكو"],
                  "block": ["اقتصاد", "أسهم", "نفط", "تضخم", "عملات"]},
    "FOOTFEED": {"must": ["مباراة", "الدوري", "كأس", "هدف", "هداف", "لاعب", "فريق", "ملعب", "دوري أبطال",
                          "لاليغا", "الليغا", "ريال مدريد", "برشلونة", "الهلال", "النصر", "الاتحاد",
                          "الأهلي", "منتخب", "كلاسيكو", "ريموتادا", "دوري روشن"],
                 "block": ["اقتصاد", "أسهم", "أنمي"]},
}

_NORM_MAP = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه"})
_TASHKEEL = re.compile(r"[\u064B-\u0652]")


def _norm(t: str) -> str:
    return _TASHKEEL.sub("", (t or "").translate(_NORM_MAP)).lower()


def key_ok(key: str, it: dict) -> bool:
    """هل الخبر يخص قسم هذه الخلاصة فعلًا؟ (سعودي · اقتصاد سعودي · ذكاء · ألعاب · برشلونة · دوريات)"""
    rule = KEY_RULES.get(key)
    if not rule:
        return True
    s = _norm((it.get("t") or "") + " " + (it.get("d") or ""))
    if any(_norm(w) in s for w in rule.get("block", [])):
        return False
    if rule.get("must") and not any(_norm(w) in s for w in rule["must"]):
        return False
    if rule.get("and") and not any(_norm(w) in s for w in rule["and"]):
        return False
    return True


def split_publisher(items: list[dict]) -> list[dict]:
    """«الخبر - الناشر» → عنوان نقي + اسم الناشر كمصدر."""
    for it in items:
        m = re.match(r"^(.{8,}?)\s+[-–—]\s+([^-–—]{2,42})$", it.get("t", ""))
        if m:
            it["t"] = m.group(1).strip()
            if not it.get("s"):
                it["s"] = m.group(2).strip()
    return items


def merge(old: list[dict], new: list[dict], limit: int, keep_days: int = KEEP_DAYS) -> list[dict]:
    """دمج تراكمي: الجديد أولًا، ثم القديم بلا تكرار (بالرابط)، ولا حذف داخل المدة."""
    cutoff = int((datetime.now(timezone.utc) - timedelta(days=keep_days)).timestamp() * 1000)
    seen: set[str] = set()
    merged: list[dict] = []
    for it in new:
        key = it["l"].split("?")[0]
        if key in seen:
            continue
        seen.add(key)
        # v19: لا يُضاف خبر تجاوز المدة — الخبر القديم يُحذف ويُستبدل بالجديد
        if (it.get("p") or 0) < cutoff:
            continue
        merged.append(it)
    for it in old:
        key = (it.get("l") or "").split("?")[0]
        if not key or key in seen:
            continue
        if (it.get("p") or 0) < cutoff:
            continue
        seen.add(key)
        merged.append(it)
    merged.sort(key=lambda x: x.get("p") or 0, reverse=True)
    return merged[:limit]


def js_json(obj) -> str:
    s = json.dumps(obj, ensure_ascii=False, separators=(", ", ": "))
    return s.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")



# ---------------------------------------------------------------- زبدة في 3 نقاط
# v27: ثلاث نقاط عربية كلها من نص الخبر نفسه — النقطة 1 ملخص، والنقطتان 2 و3
# تفاصيل/خلاصات مختلفة، وبلا أي عبارة قالبية أو جملة إنجليزية مقتطعة.
STOP_TAIL = ("اقرأ المزيد", "التفاصيل بعد قليل", "نُشر المقال", "تابعونا", "المصدر:",
             "التفاصيل الكاملة", "الصياغة الأصلية", "اقرأ أيضًا", "شاهد أيضًا")
BOILER_RE = re.compile(r"(المصدر\s*:|التفاصيل الكاملة|الصياغة الأصلية|نُشر\s|click here|read more)", re.I)
VERB_RE = re.compile(r"(أعلن|أكد|كشف|قال|أوضح|أشار|وقّع|وقع|دشّن|أطلقت|أطلق|تعتزم|يعتزم|يستعد|أفاد|"
                     r"شهد|سجّل|سجل|رفع|خفض|قرر|يواجه|تواجه|يحاول|يدور|تدور|بحث|ناقش|أضاف|أضافت|"
                     r"حذر|حذّر|طالب|دعا|أصدر|أصدرت|كشفت|أظهرت|بلغ|بلغت|وصل|وصلت|بدأ|بدأت|انتهى|"
                     r"ارتفع|انخفض|تراجع|قفز|هبط|أقر|وافق|رفض|منع|سمح|فرض|ألغى|أعاد|أعادت)")
AR_RE = re.compile(r"[\u0600-\u06FF]")


def _ar_digits(t: str) -> str:
    return (t or "").translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))


def _clip(v: str, limit: int) -> str:
    v = (v or "").strip()
    if len(v) <= limit:
        return v
    cut = v[:limit]
    return (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(" .،؛-") + "…"


def bullets3(title: str, desc: str, source: str = "", when: str = "") -> list[str]:
    """ثلاث نقاط عربية من نص الخبر: ملخص ثم تفصيلان مختلفان، بلا قوالب.

    لا نضيف «المصدر:…» ولا «التفاصيل الكاملة…»؛ ولو لم يكن في النص إلا معلومتان
    حقيقيتان نعرض اثنتين بدل حشو الثالثة بكلام لا خبر فيه.
    """
    text = plain(desc or "")
    for bad in STOP_TAIL:
        text = text.replace(bad, " ")
    text = _ar_digits(re.sub(r"\s+", " ", text)).strip()
    title = _ar_digits(re.sub(r"\s+", " ", plain(title or ""))).strip()
    title = re.sub(r"^(عاجل\s*[:|]\s*|urgent\s*[:|-]\s*)", "", title, flags=re.I)
    out: list[str] = []
    seen: list[str] = []

    def add(v: str, limit: int = 150) -> None:
        v = (v or "").strip(" .،؛-\u200f\u200e")
        if len(v) < 18 or BOILER_RE.search(v) or not AR_RE.search(v):
            return
        k = _norm(v)
        kt = _norm(title)
        if kt:
            at, bt = k.split(), kt.split()
            if at and bt and at[:min(4, len(at))] == bt[:min(4, len(bt))]:
                return                                      # صدى للعنوان داخل الوصف
        if any(k in s or s in k for s in seen):          # منع التكرار ولو بترتيب مختلف
            return
        seen.append(k)
        out.append(_clip(v, limit))

    body = re.sub(r"\s+", " ", text)
    # نقسّم دائمًا إلى جمل وبنود: الجملة الطويلة أو التي فيها فواصل تُعطي أكثر من نقطة
    sents = [x.strip() for x in re.split(r"(?<=[.!؟?])\s+", body) if x.strip()]
    clauses = []
    for sent in sents:
        if len(sent) > 60:
            clauses.extend([c.strip() for c in re.split(r"[،؛]\s+", sent) if c.strip()])
        else:
            clauses.append(sent)
    # جملة طويلة بلا فواصل: نفصلها عند روابط عربية قوية حتى تُعطي تفاصيل لا تكرار
    CONNECT = re.compile(r"\s+(?=(?:بعد|وسط|فيما|حيث|إذ|بينما|كما|وقد|وقال|وأوضح|وأضاف|مما|ليعلن|لتبدأ|في حين)\s)")
    expanded = []
    for c in clauses:
        if len(c) > 90 and "،" not in c:
            parts = [x.strip() for x in CONNECT.split(c) if x.strip()]
            if len(parts) > 1:
                expanded.extend(parts)
                continue
        expanded.append(c)
    chunks = [c for c in dict.fromkeys(expanded) if len(c) >= 14 and AR_RE.search(c)]

    def score(s: str) -> float:
        v = 1.0 if VERB_RE.search(s) else 0.0
        v += 0.6 if re.search(r"\d", s) else 0.0
        v += min(0.5, len(s) / 260.0)
        return v

    intro = ""
    first = sents[0] if sents else ""
    if first and len(first) > 200:
        first = chunks[0] if chunks else first
    # الملخص: أول بند (أو بندين) من الجملة الأولى الطويلة، والباقي يصير تفاصيل
    if first and len(first) > 85 and len(chunks) > 1:
        intro = chunks[0]
        k = 1
        while len(intro) < 42 and k < len(chunks) - 1:
            intro = intro + "، " + chunks[k]
            k += 1
    elif first and len(first) >= 25:
        intro = first
    if not intro:
        for c in chunks:
            if len(c) >= 25:
                intro = c
                break
    if intro:
        add(intro, 220)
    elif title:
        add(title, 200)

    for c in sorted([x for x in chunks if x != intro], key=lambda x: -score(x)):
        if len(out) >= 3:
            break
        add(c, 190)

    # أرقام الخبر كمعلومة أخيرة إن بقيت خانة
    if len(out) < 3:
        nums = [n for n in dict.fromkeys(re.findall(
            r"\d[\d,.]*\s?(?:مليار|مليون|ألف|دولار|ريال|يورو|جنيه|%)?", body))
            if len(re.sub(r"\D", "", n)) >= 2][:3]
        if len(nums) >= 2:
            add("أرقام الخبر: " + " · ".join(nums), 150)
    # لو ما زالت ناقصة: تفاصيل العنوان بعد «..» أو «:» أو «|» (معلومة لا حشو)
    return out[:3]


def reshape_bullets(items: list[dict]) -> int:
    """يعيد بناء b لكل عنصر بعد الترجمة (النقاط عربية 100%)."""
    n = 0
    for it in items or []:
        if not isinstance(it, dict):
            continue
        when = ""
        if it.get("p"):
            when = datetime.fromtimestamp(it["p"] / 1000, RIYADH).strftime("%d/%m %H:%M")
        b = it.get("b") or []
        bad = (not b or len(b) < 3
               or any(BOILER_RE.search(str(x)) for x in b)
               or any(not AR_RE.search(str(x)) for x in b))
        if bad:
            nb = bullets3(it.get("t", ""), it.get("d", ""), it.get("s", ""), when)
            if nb:
                it["b"] = nb
                n += 1
    return n


def shape(items: list[dict], with_img: bool) -> list[dict]:
    """يوحّد شكل الخبر ويضيف «الزبدة في 3 نقاط» (b) لكل عنصر جديد."""
    out = []
    for it in items:
        row = {"t": it.get("t", ""), "l": it.get("l", ""), "s": it.get("s", ""),
               "d": it.get("d", ""), "p": int(it.get("p") or 0)}
        if with_img:
            row["img"] = it.get("img") or ""
        if not row.get("b"):
            when = ""
            if row["p"]:
                when = datetime.fromtimestamp(row["p"] / 1000, RIYADH).strftime("%d/%m %H:%M")
            row["b"] = bullets3(row["t"], row["d"], row["s"], when)
        out.append(row)
    return out


def og_image(url: str) -> str:
    """صورة المشاركة من صفحة الخبر نفسها (og:image / twitter:image).

    صفحات Google News كبيرة (٦٠٠KB+) وتحمل الصورة في وسوم meta؛ لذلك نقرأ مساحة
    أوسع ونجرّب ترتيبي الوسم، ومنها تُستخرج صورة الخبر الحقيقية.
    """
    try:
        raw = fetch(url)
    except Exception:
        return ""
    txt = raw.decode("utf-8", "replace")[:1200000]
    pats = (
        r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image',
        r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)',
        r'"image"\s*:\s*"([^"]+\.(?:jpg|jpeg|png|webp)[^"]*)"',
        r'<img[^>]+src=["\'](https?://[^"\']+\.(?:jpg|jpeg|png|webp)[^"\']*)',
    )
    for pat in pats:
        m = re.search(pat, txt, re.I)
        if m and m.group(1).startswith("http"):
            u = unescape(m.group(1))
            if "googleusercontent" in u or "gstatic" in u:
                u = re.sub(r"=s\d+.*$", "=s0", u)
            return force_https(u)
    return ""


WIKI_UA = ("InfinityPlatformBot/1.0 (https://github.com/engraymanfm-oss/infinity-platform; "
           "contact: eng.of.infinity@gmail.com) python-urllib/3.12")
WIKI_CACHE = ROOT / 'scripts' / 'image-cache.json'
POSTERS_RE = re.compile(r"^const POSTERS=\{.*\};[ \t]*$", re.M)
CLUBS_RE = re.compile(r"^const CLUBS=\{.*\};[ \t]*$", re.M)

# خريطة الأندية: الاسم العربي كما في بيانات برشلونة → عنوان الصفحة في ويكيبيديا
CLUB_PAGES = {
    'برشلونة': 'FC Barcelona',
    'ريال مدريد': 'Real Madrid CF',
    'أتلتيكو مدريد': 'Atlético Madrid',
    'ديبورتيفو لاكورونيا': 'Deportivo de La Coruña',
    'إشبيلية': 'Sevilla FC',
    'فالنسيا': 'Valencia CF',
    'فياريال': 'Villarreal CF',
    'ريال سوسيداد': 'Real Sociedad',
    'أتلتيك بلباو': 'Athletic Bilbao',
    'ريال بيتيس': 'Real Betis',
    'خيتافي': 'Getafe CF',
    'سيلتا فيغو': 'RC Celta de Vigo',
    'أوساسونا': 'CA Osasuna',
    'مايوركا': 'RCD Mallorca',
    'جيرونا': 'Girona FC',
    'إسبانيول': 'RCD Espanyol',
    'لاس بالماس': 'UD Las Palmas',
    'رايو فاييكانو': 'Rayo Vallecano',
    'ألافيس': 'Deportivo Alavés',
    'إلتشي': 'Elche CF',
    'ليفانتي': 'Levante UD',
    'ألميريا': 'UD Almería',
    'إيبار': 'SD Eibar',
    'غرناطة': 'Granada CF',
    'قادش': 'Cádiz CF',
    'بلد الوليد': 'Real Valladolid',
}


def wiki_thumb(title: str, size: int = 500) -> str:
    """صورة الصفحة (بوستر فيلم أو شعار نادٍ) من ويكيبيديا الإنجليزية."""
    q = urllib.parse.urlencode({
        'action': 'query', 'titles': title, 'prop': 'pageimages',
        'pithumbsize': size, 'format': 'json', 'redirects': '1', 'pilicense': 'any',
    })
    url = 'https://en.wikipedia.org/w/api.php?' + q
    req = urllib.request.Request(url, headers={'User-Agent': WIKI_UA, 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read())
    for page in (data.get('query', {}).get('pages', {}) or {}).values():
        thumb = page.get('thumbnail', {}).get('source', '')
        if thumb:
            return thumb.split('?utm_')[0]
    return ''


def wiki_search_image(title: str) -> str:
    """بحث في ويكيبيديا حين لا تحمل الصفحة المطابقة صورة مباشرة."""
    q = urllib.parse.urlencode({
        'action': 'query', 'list': 'search', 'srsearch': title + ' film', 'srlimit': '3',
        'format': 'json',
    })
    req = urllib.request.Request('https://en.wikipedia.org/w/api.php?' + q,
                                 headers={'User-Agent': WIKI_UA, 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read())
    for hit in data.get('query', {}).get('search', [])[:2]:
        img = wiki_thumb(hit.get('title', ''))
        if img:
            return img
    return ''


def load_cache() -> dict:
    try:
        return json.loads(WIKI_CACHE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def save_cache(cache: dict) -> None:
    try:
        WIKI_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding='utf-8')
    except OSError:
        pass


def movie_titles(html: str) -> list[str]:
    out: list[str] = []
    bo = re.search(r"^const BOX_OFFICE=(\{.*?\n\});", html, re.M | re.S)
    if bo:
        out += re.findall(r"t:'([^']+)'", bo.group(1))
    genres = re.search(r"^const MOVIE_GENRES = \[.*?^\];", html, re.M | re.S)
    if genres:
        out += re.findall(r"\['[^']*',\s*'([^']+)',\s*\d{4}", genres.group(0))
    seen, uniq = set(), []
    for t in out:
        t = t.strip()
        if t and t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq


def club_names(html: str) -> list[str]:
    m = re.search(r"^const BARCA_DATA=(\{.*\});[ \t]*$", html, re.M)
    names: list[str] = ['برشلونة']
    if m:
        for fixture in re.findall(r'"m":\s*"([^"]+)"', m.group(1)):
            for part in re.split(r'\s*[×xX]\s*', fixture):
                part = part.strip()
                if part and part not in names:
                    names.append(part)
    return names


def refresh_clubs(html: str) -> tuple[str, int]:
    """شعارات الأندية بمفاتيح عربية (أسماء الفرق كما تظهر في بيانات المنصة)."""
    found = CLUBS_RE.search(html)
    existing: dict[str, str] = {}
    if found:
        try:
            existing = json.loads(found.group(0)[len('const CLUBS='):-1])
        except ValueError:
            existing = {}
    cache = load_cache()
    out: dict[str, str] = {}
    added = 0
    for arabic in club_names(html):
        page = CLUB_PAGES.get(arabic)
        if not page:
            continue
        img = existing.get(arabic) or existing.get(page) or cache.get('CLUBS:' + page, '')
        if not img:
            try:
                img = wiki_thumb(page)
            except Exception as exc:  # noqa: BLE001
                print(f"   · CLUBS {arabic!r} skipped — {type(exc).__name__}")
                img = ''
            cache['CLUBS:' + page] = img
            time.sleep(0.5)
        if img:
            out[arabic] = img
            added += 1
    save_cache(cache)
    block = 'const CLUBS=' + js_json(out) + ';'
    if found:
        html = CLUBS_RE.sub(lambda _m: block, html, count=1)
    else:
        html = re.sub(r"^(const CURATED_AT=)", block + r"\n\1", html, count=1, flags=re.M)
    return html, added


def refresh_wiki_map(html: str, kind: str, titles: list[str], budget: int = 70) -> tuple[str, int]:
    """يكتب/يحدّث const POSTERS أو const CLUBS بصورة حقيقية لكل عنوان (بلا تكرار)."""
    reg = POSTERS_RE if kind == 'POSTERS' else CLUBS_RE
    found = reg.search(html)
    existing: dict[str, str] = {}
    if found:
        try:
            existing = json.loads(found.group(0)[len('const ' + kind + '='):-1])
        except ValueError:
            existing = {}
    cache = load_cache()
    added = 0
    for title in titles:
        if not title or existing.get(title):
            continue
        if budget <= 0:
            break
        key = kind + ':' + title
        img = cache.get(key, '')
        if not img:
            try:
                img = wiki_thumb(title)
                if not img and kind == 'POSTERS':
                    time.sleep(0.4)
                    img = wiki_search_image(title)
            except Exception as exc:  # noqa: BLE001 - عنوان واحد لا يوقف التشغيل
                print(f"   · {kind} {title!r} skipped — {type(exc).__name__}")
                img = ''
            cache[key] = img
            budget -= 1
            time.sleep(0.5 if img else 0.2)
        if img:
            existing[title] = img
            added += 1
    save_cache(cache)
    block = 'const ' + kind + '=' + js_json(existing) + ';'
    if found:
        html = reg.sub(lambda _m: block, html, count=1)
    else:
        html = re.sub(r"^(const CURATED_AT=)", block + r"\n\1", html, count=1, flags=re.M)
    return html, added


def fill_og(curated: dict, snapshot: dict) -> int:
    """يكمل الصور الناقصة في CURATED/SNAPSHOT من og:image — بعدد محدود لكل تشغيل."""
    cands = []
    for k, items in curated.items():
        for it in items:
            if not it.get("img") and it.get("l"):
                cands.append(((it.get("p") or 0), k, it))
    cands.sort(key=lambda r: r[0], reverse=True)
    picked, per, budget = [], {}, MAX_OG
    for row in cands:
        if budget <= 0:
            break
        if per.get(row[1], 0) >= OG_LIMIT:
            continue
        per[row[1]] = per.get(row[1], 0) + 1
        budget -= 1
        picked.append(row)
    if not picked:
        return 0

    def work(row):
        _, k, it = row
        try:
            return k, it.get("l"), og_image(it.get("l", ""))
        except Exception:  # noqa: BLE001 - صورة واحدة لا توقف التشغيل
            return k, it.get("l"), ""

    found = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        for k, link, img in pool.map(work, picked):
            if not img:
                continue
            for it in curated.get(k, []):
                if it.get("l") == link:
                    it["img"] = img
            for it in snapshot.get(k, []):
                if it.get("l") == link and not it.get("img"):
                    it["img"] = img
            found += 1
    return found


def _js_array(block: str, key: str) -> list:
    """يقرأ مصفوفة JS بسيطة (كائنات نصية) من نص الكتالوج."""
    i = block.find(key + ":[")
    if i < 0:
        return []
    start = block.index("[", i)
    depth = 0
    in_str = False
    esc = False
    for j in range(start, len(block)):
        ch = block[j]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(block[start:j + 1])
                    except Exception:
                        return []
    return []


AR_MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
                "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]


def merge_catalog(html: str) -> tuple[str, int]:
    """يدمج كتالوج الأفلام الجديد (scripts/catalog.json) في MOVIE_CATALOG بلا حذف أي عنوان قديم."""
    p = ROOT / "scripts" / "catalog.json"
    if not p.exists():
        return html, 0
    try:
        cat = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return html, 0
    m = re.search(r"const MOVIE_CATALOG=\{.*?\};\n", html, re.S)
    if not m:
        return html, 0
    block = m.group(0)

    def comp(x):
        return {"n": x.get("en", ""), "a": x.get("ar", ""),
                "d": "%04d-%02d-%02d" % (x.get("y", 0), x.get("m", 1), x.get("d", 1)),
                "g": (x.get("g") or [])[:2], "i": x.get("img", ""),
                "u": x.get("page", ""), "s": x.get("studio", "")}

    new = [comp(x) for x in cat if x.get("en")]
    old_recent = _js_array(block, "recent")
    old_up = _js_array(block, "upcoming")
    today = datetime.now(RIYADH).date().isoformat()

    def merge(old, items, desc):
        seen = {o.get("n") for o in old}
        out = list(old) + [n for n in items if n.get("n") not in seen]
        out.sort(key=lambda x: x.get("d", ""), reverse=desc)
        return out[:220]

    recent = merge(old_recent, [x for x in new if x["d"] <= today], True)
    up = merge(old_up, [x for x in new if x["d"] > today], False)
    d = datetime.now(RIYADH).date()
    stamp = "%d %s %d" % (d.day, AR_MONTHS_AR[d.month - 1], d.year)
    line = ("const MOVIE_CATALOG={updated:'%s',recent:%s,upcoming:%s};\n"
            % (stamp, json.dumps(recent, ensure_ascii=False, separators=(",", ":")),
               json.dumps(up, ensure_ascii=False, separators=(",", ":"))))
    return html[:m.start()] + line + html[m.end():], len(recent) + len(up)


def refresh_anime_genres() -> int:
    """يحدّث data/anime-top30.json (أفضل 100 لكل نوع) من AniList وJikan.

    يعمل داخل الأكشن اليومي: كل نوع يُجلب من جديد، والملف يُكتب تراكميًا.
    فشل النوع الواحد لا يوقف البقية.
    """
    try:
        import build_anime_genres as B
    except Exception as exc:  # noqa: BLE001
        print(f"   !! مولّد الأنمي غير متاح: {exc}", file=sys.stderr)
        return 0
    out = ROOT / "data" / "anime-top30.json"
    data = {}
    if out.exists():
        try:
            data = json.loads(out.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data.setdefault("genres", {})
    done = 0
    for g in B.GENRES:
        try:
            key, rec = B.build_one(g)
        except Exception:
            continue
        if rec.get("items"):
            # تراكمي بلا حذف: الجديد أولًا ثم المحفوظ من الدورات السابقة
            prev = ((data["genres"].get(key) or {}).get("items")) or []
            if prev:
                seen = {it.get("u") or it.get("t") for it in rec["items"]}
                merged = list(rec["items"])
                for it in prev:
                    k = it.get("u") or it.get("t")
                    if not k or k in seen:
                        continue
                    merged.append(it)
                    seen.add(k)
                rec["items"] = merged
            data["genres"][key] = rec
            done += 1
        time.sleep(2)
    if done:
        data["updated"] = datetime.now(RIYADH).date().isoformat()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return done


def fetch_anime_catalog() -> int:
    """v19: كتالوج الأنمي (آخر شهرين + القادم) من AniList إلى data/anime-catalog.json."""
    import json as _json
    import urllib.request as _rq
    F = "title{romaji english native} coverImage{large} genres startDate{year month day} siteUrl averageScore episodes isAdult"
    now = datetime.now(RIYADH)
    start = (now - timedelta(days=60)).strftime("%Y%m%d")
    end = now.strftime("%Y%m%d")
    q = ("{recent: Page(perPage:30){media(type:ANIME,startDate_greater:" + start + ",startDate_lesser:" + end +
         ",sort:POPULARITY_DESC,isAdult:false){" + F + "}}"
         "upcoming: Page(perPage:30){media(type:ANIME,startDate_greater:" + end + ",sort:POPULARITY_DESC,isAdult:false){" + F + "}}}")
    req = _rq.Request("https://graphql.anilist.co", data=_json.dumps({"query": q}).encode(),
                      headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": UA})
    with _rq.urlopen(req, timeout=40) as r:
        page = (_json.loads(r.read().decode("utf-8")).get("data") or {})

    def clean(ms):
        out = []
        for m in ms or []:
            if m.get("isAdult") or "Hentai" in ((m.get("genres") or [])):
                continue
            out.append({"t": m.get("title") or {}, "c": ((m.get("coverImage") or {}).get("large") or ""),
                        "g": m.get("genres") or [], "d": m.get("startDate") or {}, "u": m.get("siteUrl") or "",
                        "s": m.get("averageScore"), "e": m.get("episodes")})
        return out
    cat = {"updated": now.strftime("%-d %B %Y"), "src": "AniList",
           "recent": clean((page.get("recent") or {}).get("media")),
           "upcoming": clean((page.get("upcoming") or {}).get("media"))}
    if not cat["recent"] and not cat["upcoming"]:
        return 0
    (ROOT / "data" / "anime-catalog.json").write_text(
        _json.dumps(cat, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return len(cat["recent"]) + len(cat["upcoming"])


def refresh_movies_top30() -> int:
    """يحدّث data/movies-top30.json (أفضل 100 لكل نوع) من IMDb وRotten Tomatoes.

    يعمل داخل الأكشن اليومي بجانب الأنمي: كل أنواع الأفلام تُحسب من جديد،
    وكاش IMDb لا يُنزّل مرتين في اليوم. فشل نوع واحد لا يمسّ البقية.
    """
    try:
        import build_movies_top30 as B
    except Exception as exc:  # noqa: BLE001
        print(f"   !! مولّد الأفلام غير متاح: {exc}", file=sys.stderr)
        return 0
    saved_argv = sys.argv
    sys.argv = ["build_movies_top30.py"]
    try:
        B.main()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"   !! الأفلام تعذّر: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 0
    finally:
        sys.argv = saved_argv
    try:
        data = json.loads((ROOT / "data" / "movies-top30.json").read_text(encoding="utf-8"))
    except Exception:
        return 0
    return len([g for g in (data.get("genres") or {}).values() if g.get("items")])


def refresh_barca_fixtures(html: str) -> tuple[str, int]:
    """v22: مواعيد ونتائج برشلونة الحقيقية (لا ليغا · دوري الأبطال · كأس الملك) من ESPN.

    البطاقة في الرئيسية تختار المباراة الجارية الآن أو الأقرب تلقائيًا بوقت انطلاقها
    بتوقيت الرياض — لا بالنص العربي — فلا تُقفز مباراة اليوم لمباراة بعد أيام.
    """
    try:
        import barca_fixtures as B
        data = B.collect()
    except Exception as exc:  # noqa: BLE001
        print(f"   !! ESPN لمواعيد برشلونة غير متاح: {type(exc).__name__}", file=sys.stderr)
        return html, 0
    if not data.get("fixtures"):
        return html, 0
    m = re.search(r"^const BARCA_DATA=(\{.*\});[ \t]*$", html, re.M)
    if not m:
        return html, 0
    try:
        bd = json.loads(m.group(1))
    except Exception:
        return html, 0

    def clean(rows, n=None):
        out = []
        for r in (rows if n is None else rows[-n:]):
            out.append({"iso": r["iso"], "d": r["d"], "c": r["c"], "m": r["m"], "t": r["t"],
                        "state": r["state"], "minute": r.get("minute", ""),
                        "hs": r.get("hs"), "as": r.get("as")})
        return out

    bd["live"] = clean(data.get("live") or [])
    bd["fixtures"] = clean(data["fixtures"])
    bd["results"] = clean(data.get("results") or [], 5)
    bd["fixturesSrc"] = "ESPN — مواعيد برشلونة (لا ليغا · دوري أبطال أوروبا · كأس الملك) بتوقيت الرياض"
    bd["fixturesAt"] = data["updated"]
    payload = json.dumps(bd, ensure_ascii=False, separators=(",", ":"))
    html = html[:m.start()] + "const BARCA_DATA=" + payload + ";" + html[m.end():]
    return html, len(bd["fixtures"])


FRAG_READER = "https://r.jina.ai/https://www.fragrantica.com"


def fragrantica_top(limit: int = 10) -> list[dict]:
    """قائمة Fragrantica الحية «Most Popular Perfumes» مع رابط كل عطر.

    تُقرأ من تذييل أي صفحة عطر عبر قارئ نصي، لأن الموقع يحجب الطلبات المباشرة.
    """
    try:
        import urllib.request
        req = urllib.request.Request(FRAG_READER + "/perfume/Tom-Ford/Ombre-Leather-2018-50239.html",
                                     headers={"User-Agent": "Mozilla/5.0"})
        txt = urllib.request.urlopen(req, timeout=90).read().decode("utf-8", "ignore")
    except Exception as exc:  # noqa: BLE001
        print(f"   !! Fragrantica غير متاح: {type(exc).__name__}", file=sys.stderr)
        return []
    tail = txt.split("Most Popular Perfumes")[-1][:6000]
    out, seen = [], set()
    for name, url in re.findall(r"\[([^\]]{3,60})\]\((https://www\.fragrantica\.com/perfume/[^)]+)\)", tail):
        name = name.strip()
        if name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "url": url})
        if len(out) >= limit:
            break
    return out


def refresh_perfumes(html: str) -> tuple[str, int]:
    """يحدّث ترتيب Fragrantica Top 10 داخل قسم العطور، بلا حذف أي عطر من المجموعة."""
    top = fragrantica_top(10)
    if len(top) < 5:
        return html, 0
    ids = []
    for t in top:
        m = re.search(r"/([A-Za-z0-9\-]+?)-(\d+)\.html$", t["url"])
        if m:
            ids.append(m.group(2))
    if len(ids) < 5:
        return html, 0
    m = re.search(r"const PERF_TOP10=\[([^\]]*)\];", html)
    if not m:
        return html, 0
    old = re.findall(r"'([^']+)'", m.group(1))
    # أبقِ المعرّفات المعروفة أولًا بحسب ترتيب Fragrantica، ثم بقية القائمة القديمة
    ordered = [x for x in old if x in ids] + [x for x in old if x not in ids]
    line = "const PERF_TOP10=[" + ",".join("'%s'" % x for x in ordered) + "];"
    return html[:m.start()] + line + html[m.end():], len(top)


def js_json_pairs(items) -> str:
    return json.dumps(items, ensure_ascii=False, separators=(",", ":"))



# ---------------------------------------------------------------- مصادر تقرير المستخدم (72 صفحة)
# المصادر التي لها خلاصة عامة تُجلب عبر Google News مقيّدة بالموقع نفسه، فلا يدخل
# خبر من موقع لم يُطلبه. المفاتيح هنا تُستخدم كذلك في الصفحة (SEC_FEEDS).
SOURCE_FEEDS = {
    "ARSP": ("https://news.google.com/rss/search?hl=ar&gl=SA&ceid=SA:ar&q="
             "site:kooora.com+OR+site:filgoal.com+OR+site:yallakora.com+OR+site:goal.com+OR+site:beinsports.com"
             "+OR+site:arabic.sport360.com+OR+site:marca.com+when:3d", "رياضة عربية — مصادر التقرير"),
    "ARCIN": ("https://news.google.com/rss/search?hl=ar&gl=SA&ceid=SA:ar&q="
              "site:elcinema.com+OR+site:etbilarabi.com+when:5d", "سينما عربية — مصادر التقرير"),
    "ARTECH": ("https://news.google.com/rss/search?hl=ar&gl=SA&ceid=SA:ar&q="
               "site:teqnyatoday.com+OR+site:technologyarabia.com+OR+site:aitnews.com+when:3d",
               "تقنية عربية — مصادر التقرير"),
    "ARECON": ("https://news.google.com/rss/search?hl=ar&gl=SA&ceid=SA:ar&q="
               "site:asharqbusiness.com+OR+site:aleqt.com+OR+site:sa.investing.com+when:3d",
               "اقتصاد — مصادر التقرير"),
    "ARCARS": ("https://news.google.com/rss/search?hl=ar&gl=SA&ceid=SA:ar&q="
               "site:arabgt.com+OR+site:arabsauto.com+OR+site:syarah.com+when:7d",
               "سيارات — مصادر التقرير"),
    # v19 — المصادر المطلوبة: رويترز وCNN وMBC · التقنية بلا حدود وتيك بيلز وعمر دايزر
    "ARNEW19": ("https://news.google.com/rss/search?hl=ar&gl=SA&ceid=SA:ar&q="
                "site:reuters.com+OR+site:arabic.cnn.com+OR+site:cnn.com+OR+site:mbc.net+when:2d",
                "رويترز وCNN وMBC"),
    "ARTECH19": ("https://news.google.com/rss/search?hl=ar&gl=SA&ceid=SA:ar&q="
                 "site:unlimit-tech.com+OR+site:techpills.net+OR+site:omardizer.com+when:14d",
                 "التقنية بلا حدود وتيك بيلز وعمر دايزر"),
}

# مراجع التحقق والتصنيف (لا تُجلب كأخبار: تُعرض روابط في المنصة)
SOURCE_LINKS = {
    "devices": ["https://nanoreview.net", "https://www.antutu.com", "https://daleelmob.com", "https://mobizil.com"],
    "ai": ["https://daleelai.org", "https://3aqel.com", "https://www.braintrust.dev", "https://langfuse.com",
           "https://phoenix.arize.com", "https://deepeval.com", "https://ragas.io", "https://www.promptfoo.dev"],
    "perfumes": ["https://www.parfumo.com", "https://www.sephora.me", "https://avantistor.com", "https://larochelle.sa"],
    "news": ["https://www.spa.gov.sa", "https://www.alarabiya.net", "https://www.alekhbariya.net",
             "https://www.aljazeera.net", "https://www.bbc.com/arabic", "https://www.asharq.com",
             "https://www.reuters.com", "https://arabic.cnn.com", "https://www.mbc.net",
             "https://www.okaz.com.sa", "https://www.aleqt.com",
             "https://datasaudi.sa/ar", "https://www.crunchyroll.com/ar",
             "https://myanimelist.net/news", "https://www.imdb.com/news/",
             "https://editorial.rottentomatoes.com/", "https://www.unlimited-tech.com",
             "https://techpills.net", "https://omardizer.com"],
    "cars": ["https://www.arabgt.com", "https://www.arabsauto.com", "https://www.syarah.com"],
}


def merge_source_feeds(feeds: dict, curated: dict, snapshot: dict) -> list[str]:
    """يضيف خلاصات المصادر الجديدة للتي في الصفحة، ويرجع المفاتيح القابلة للتحديث."""
    added = []
    for key, (url, name) in SOURCE_FEEDS.items():
        if key in curated or key in snapshot:
            feeds.setdefault(key, (url, name))
            added.append(key)
    return added


def source_health() -> None:
    """فحص خفيف لمراجع التحقق — لا يفشل التحديث إن تعذّر أحدها."""
    ok = 0
    for kind, urls in SOURCE_LINKS.items():
        for u in urls[:4]:
            try:
                req = urllib.request.Request(u, method="HEAD", headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=8) as r:
                    if r.status < 400:
                        ok += 1
            except Exception:
                continue
    print(f"   · مراجع التحقق: {ok} استجابت الآن", file=sys.stderr)


def apply_results(curated: dict, snapshot: dict, results: dict, feeds: dict) -> list[str]:
    """يكتب نتائج الخلاصات في CURATED وSNAPSHOT، ويرجع الخلاصات التي بقيت بلا CURATED.

    "لا نبتكر قسمًا" تعني ألا ننشئ مفتاحًا لا وجود له في بيانات الصفحة؛ والوجود
    يشمل CURATED أو SNAPSHOT أو المفاتيح المعلنة صراحةً في NEW_DECLARED_KEYS.
    سابقًا كان المفتاح الموجود في SNAPSHOT وحده (RT · ARAB · NINE5 · ANDR · XDA ·
    MALN) لا يُكتب له CURATED أبدًا، فيظهر 0 curated في كل دورة رغم امتلاء
    snapshot — وهذا سبب الست خلاصات الفارغة.
    """
    for key, items in results.items():
        cum = key in CUMULATIVE_KEYS
        known = key in curated or key in snapshot or key in NEW_DECLARED_KEYS
        if not known:
            continue
        curated[key] = shape(merge(curated.get(key, []), items, MAX_CUR,
                                   CUM_KEEP_DAYS if cum else KEEP_DAYS), True)
        snapshot[key] = shape(merge(snapshot.get(key, []), items,
                                    CUM_MAX_SNAP if cum else MAX_SNAP,
                                    CUM_KEEP_DAYS if cum else KEEP_DAYS), True)

    # حرس: أي خلاصة في الصفحة معها عناصر في snapshot وبلا شيء في CURATED تُطبع
    # صراحةً — كان هذا العيب يمرّ صامتًا في السجل.
    return sorted(k for k, v in snapshot.items()
                  if (v or []) and not (curated.get(k) or []) and k in feeds)


SECTION = chosen_section()


def main() -> int:
    if not INDEX.exists():
        print(f"!! {INDEX} not found", file=sys.stderr)
        return 1
    html = INDEX.read_text(encoding="utf-8")
    missing = [m for m in V8_MARKERS if m not in html]
    if missing:
        print("!! index.html is not the v8 page (missing markers: " + ", ".join(missing) + ")", file=sys.stderr)
        return 1

    feeds = {m.group(1): (m.group(2), m.group(4)) for m in FEED_LINE.finditer(html)}
    if not feeds:
        print("!! no FEEDS parsed from index.html", file=sys.stderr)
        return 1

    def grab(name: str):
        m = re.search(r"^const " + name + r"=(\{.*\});[ \t]*$", html, re.M)
        if not m:
            raise SystemExit(f"!! const {name} block not found")
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"!! const {name} is not valid JSON: {exc}")

    curated = grab("CURATED")
    snapshot = grab("SNAPSHOT")
    # v18: مصادر التقرير — خلاصات مقيّدة بمواقع المصادر نفسها
    extra_keys = merge_source_feeds(feeds, curated, snapshot)
    if extra_keys:
        print("   · خلاصات مصادر التقرير: " + " · ".join(extra_keys), file=sys.stderr)
    try:
        source_health()
    except Exception:
        pass
    before = (json.dumps(curated, ensure_ascii=False, sort_keys=True),
              json.dumps(snapshot, ensure_ascii=False, sort_keys=True))

    results: dict[str, list[dict]] = {}

    def work(key: str):
        url, name = feeds[key]
        try:
            items = parse_feed(fetch(url), name)
            if not items:
                raise ValueError("feed returned no usable items")
            if key in GN_KEYS:
                items = split_publisher(items)
            if key in KEY_RULES:
                kept = [it for it in items if key_ok(key,it)]
                print(f"   · {key:9s} فلتر القسم: {len(kept)}/{len(items)}")
                items = kept
                if not items:
                    raise ValueError("no items match this section's keywords")
            return key, items, None
        except Exception as exc:  # noqa: BLE001 - one feed must not stop the rest
            return key, [], f"{type(exc).__name__}: {exc}"

    keys = sorted(feeds)
    if SECTION != "all":
        wanted = SECTION_FEEDS.get(SECTION) or set()
        keys = [k for k in keys if k in wanted]
        print(f"   · قسم يدوي: {SECTION} — {len(keys)} خلاصة", file=sys.stderr)
    with ThreadPoolExecutor(max_workers=8) as pool:
        for key, items, err in pool.map(work, keys):
            if items:
                results[key] = items
            else:
                print(f"   · {key:8s} skipped — {err}")

    if keys and not results:
        print("!! every feed failed; index.html left untouched", file=sys.stderr)
        # في الدورة الكاملة نفشل صراحةً؛ أما القسم اليدوي فيكمل ما يخصّه (مباريات · كتالوجات)
        if SECTION == "all":
            return 1
        print(f"   · قسم {SECTION}: تُكمل بقية خطوات القسم بلا أخبار", file=sys.stderr)

    empty_cur = apply_results(curated, snapshot, results, feeds)
    if empty_cur:
        print("   !! خلاصات بلا CURATED: " + " · ".join(empty_cur), file=sys.stderr)

    # كل عنوان أو ملخص غير عربي (The Verge · IGN · Variety · ANN · MALN · 9to5Mac …)
    # يُترجم إلى العربية قبل الكتابة، بكاش محلي يمنع تكرار الترجمة.
    try:
        translated = translate_ar.arabize_blocks(curated, snapshot)
        print(f"   · ترجمة عربية {translated} نصًا")
        fixed = 0
        for _block in (curated, snapshot):
            for _k, _items in (_block or {}).items():
                fixed += reshape_bullets(_items)
        print(f"   · نقاط عربية بعد الترجمة: {fixed} خبرًا")
    except Exception as exc:  # noqa: BLE001 - فشل الترجمة لا يمنع تحديث الأخبار
        print(f"   !! الترجمة تعذّرت: {type(exc).__name__}: {exc}", file=sys.stderr)

    with_img = fill_og(curated, snapshot)
    print(f"   · صور og:image مكملة {with_img}")

    # v19: حذف كل خبر تجاوز 24 ساعة من كل أقسام الأخبار (عدا الأفلام والأنمي)
    def _purge(d: dict, hours: float) -> int:
        cut = int((datetime.now(timezone.utc) - timedelta(hours=hours)).timestamp() * 1000)
        gone = 0
        for k in list(d.keys()):
            if k in CUMULATIVE_KEYS:
                continue
            keep = [it for it in (d.get(k) or []) if (it.get("p") or 0) >= cut]
            gone += len(d.get(k) or []) - len(keep)
            d[k] = keep
        return gone
    purged = (_purge(curated, 24) + _purge(snapshot, 24)) if SECTION in ("all", "news", "ai", "apps_games") else 0
    print(f"   · حذف أخبار أقدم من 24 ساعة: {purged}")

    after = (json.dumps(curated, ensure_ascii=False, sort_keys=True),
             json.dumps(snapshot, ensure_ascii=False, sort_keys=True))
    changed = before != after

    # صور حقيقية: بوسترات الأفلام + شعارات الأندية (تُكمَّل مرة واحدة وتُحفظ في index.html)
    posters = crests = 0
    if SECTION in ("all", "anime_movies", "football"):
        html, posters = refresh_wiki_map(html, 'POSTERS', movie_titles(html))
        html, crests = refresh_clubs(html)
        print(f'   · صور: {posters} بوستر فيلم · {crests} شعار نادٍ')

    # v22: مواعيد برشلونة الحقيقية — تُحدَّث في كل تشغيل مهما كانت الأخبار
    n_fx = 0
    if SECTION in ("all", "football"):
        html, n_fx = refresh_barca_fixtures(html)
        if n_fx:
            print(f"   · برشلونة: {n_fx} مباراة قادمة من ESPN")
    html_touched = bool(n_fx or posters or crests)

    now = datetime.now(RIYADH).replace(microsecond=0)
    stamp_line = f'const CURATED_AT="{now.isoformat()}";'

    if changed or html_touched or "const CURATED_AT=" not in html:
        if "const CURATED_AT=" in html:
            html = re.sub(r"^const CURATED_AT=.*$", stamp_line, html, count=1, flags=re.M)
        else:
            html = re.sub(r"^(const CURATED=)", stamp_line + r"\n\1", html, count=1, flags=re.M)
        if changed:
            html = re.sub(r"^const CURATED=\{.*\};[ \t]*$", "const CURATED=" + js_json(curated) + ";",
                          html, count=1, flags=re.M)
            html = re.sub(r"^const SNAPSHOT=\{.*\};[ \t]*$", "const SNAPSHOT=" + js_json(snapshot) + ";",
                          html, count=1, flags=re.M)
        # كتالوج الأفلام: دمج تراكمي (لا يُحذف عنوان قديم) من scripts/catalog.json
        if SECTION in ("all", "anime_movies"):
            html, cat_n = merge_catalog(html)
            if cat_n:
                print(f"movie catalog merged · {cat_n} titles", file=sys.stderr)
        INDEX.write_text(html, encoding="utf-8")
        # أنمي: أفضل 100 لكل نوع (AniList + Jikan) إلى data/anime-top30.json
        if SECTION in ("all", "anime_movies"):
            try:
                genres_n = refresh_anime_genres()
                if genres_n:
                    print(f"anime genres refreshed · {genres_n}", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001
                print(f"   !! الأنمي تعذّر: {type(exc).__name__}", file=sys.stderr)
            # أفلام: أفضل 100 لكل تصنيف (IMDb + Rotten Tomatoes) إلى data/movies-top30.json
            try:
                mv_n = refresh_movies_top30()
                if mv_n:
                    print(f"movie genres refreshed · {mv_n}", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001
                print(f"   !! الأفلام تعذّرت: {type(exc).__name__}", file=sys.stderr)

    # v19: كتالوج الأنمي + مزامنة النسخ المدمجة داخل الصفحة
    if SECTION in ("all", "anime_movies"):
        try:
            n_cat = fetch_anime_catalog()
            if n_cat:
                print(f"anime catalog · {n_cat}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            print(f"   !! كتالوج الأنمي تعذّر: {type(exc).__name__}", file=sys.stderr)

    # v27: جدول المباريات (ESPN + يلا كورة) ثم بيانات الزبدة للأفلام والأنمي
    if SECTION in ("all", "football"):
        try:
            import subprocess
            subprocess.run([sys.executable, str(HERE / "update_fixtures.py")], check=False, timeout=240)
        except Exception as exc:                                # noqa: BLE001
            print(f"   !! جدول المباريات تعذّر: {type(exc).__name__}: {exc}", file=sys.stderr)
    if SECTION in ("all", "anime_movies", "apps_games"):
        try:
            import b3_meta
            b3_meta.main()
        except Exception as exc:                                # noqa: BLE001
            print(f"   !! بيانات الزبدة تعذّرت: {type(exc).__name__}: {exc}", file=sys.stderr)

    # شباك التذاكر السعودي: data/box-office.json يتحدث كل 3 ساعات مع دورة الأخبار
    # (muvi + VOX + TMDB region=SA). فشله لا يوقف الدورة ولا يمسح الملف السابق.
    if SECTION in ("all", "anime_movies", "boxoffice"):
        try:
            import subprocess
            subprocess.run([sys.executable, str(HERE / "update_box_office.py")],
                           check=False, timeout=900)
        except Exception as exc:                                # noqa: BLE001
            print(f"   !! شباك التذاكر تعذّر: {type(exc).__name__}: {exc}", file=sys.stderr)

    # v38: ترجمة إنجليزية بالذكاء الاصطناعي للعناوين والنقاط المتجددة.
    # تعمل فقط لو وُجد GEMINI_API_KEY أو GROQ_API_KEY أو OPENAI_API_KEY في البيئة،
    # وبلا مفتاح تطبع سطرًا وتنتهي — الدورة لا تتأثر.
    try:
        import build_i18n_ai
        build_i18n_ai.main()
    except Exception as exc:                                    # noqa: BLE001
        print(f"   !! ترجمة en بالذكاء الاصطناعي تعذّرت: {type(exc).__name__}: {exc}", file=sys.stderr)

    total = sum(len(v) for v in results.values())
    print(f"[{SECTION}] {'updated' if changed else 'no content change'} · {len(results)}/{len(keys)} feeds · "
          f"{total} items fetched · CURATED_AT={now.isoformat()}")
    for key in sorted(results):
        print(f"   · {key:8s} {len(curated.get(key, [])):>2} curated / {len(snapshot.get(key, [])):>2} snapshot")
    return 0


if __name__ == "__main__":
    sys.exit(main())
