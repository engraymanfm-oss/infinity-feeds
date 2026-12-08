#!/usr/bin/env python3
"""ترجمة إنجليزية بالذكاء الاصطناعي — تُشغَّل داخل دورة الأخبار (update_news.py).

الفرق عن build_i18n_en.py: ذاك يستخدم translate.googleapis.com (ترجمة حرفية ركيكة)،
وهذا يستخدم نموذجًا لغويًا حقيقيًا فيكتب إنجليزية طبيعية للعناوين والملخصات والنقاط
ونصوص الواجهة، ويحفظ الناتج في i18n/en-ai.json ثم يبني i18n/en-ai-dict.js.

المفاتيح تُقرأ من بيئة التشغيل فقط (GitHub Secrets) ولا تُكتب في المستودع:
  GEMINI_API_KEY  ·  GROQ_API_KEY  ·  OPENAI_API_KEY
بلا أي مفتاح: يطبع سطرًا وينتهي بنجاح (0) — الدورة لا تنكسر أبدًا.

اختياري: AI_MAX_STRINGS (عدد النصوص في التشغيل الواحد، الافتراضي 240)
         AI_MODEL       (اسم الموديل)
         AI_DRY=1       (يسرد المرشحين فقط بلا ترجمة)
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
INDEX = os.path.join(ROOT, "index.html")
OUT_AI = os.path.join(ROOT, "i18n", "en-ai.json")
OVR = os.path.join(ROOT, "i18n", "overrides.json")
MAP = os.path.join(ROOT, "i18n", "en_map.json")

AR = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
MAX_PER_RUN = int(os.environ.get("AI_MAX_STRINGS", "240"))
BATCH = int(os.environ.get("AI_BATCH", "16"))
BUDGET_S = float(os.environ.get("AI_BUDGET", "420"))

SYS = (
    "You are the Arabic→English editor of an Arabic news and technology platform. "
    "Translate every item of the JSON array you receive into natural, professional, idiomatic English, "
    "the way a native editor writes for a magazine — meaning first, never word for word. "
    "Keep names, brands, products, numbers, dates, clocks, URLs and emoji exactly as they are; "
    "keep Arabic proper nouns that have a Latin form in that Latin form. "
    "Headlines stay headlines, buttons stay buttons, captions stay captions, and each translation keeps "
    "about the same length as its source. Never add notes, explanations, transliteration or quotation "
    "marks around the result, never merge or split items. "
    "Reply with a JSON array of strings only: exactly one English string per item, same order and same "
    "count. If an item is already English, return it unchanged."
)


# ----------------------------------------------------------------- المزوّدون
def provider():
    """يرجّع (kind, base, model, key) أو None لو ما فيه مفتاح."""
    g = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if g:
        return ("gemini", "https://generativelanguage.googleapis.com/v1beta",
                os.environ.get("AI_MODEL", "gemini-2.5-flash"), g)
    q = (os.environ.get("GROQ_API_KEY") or "").strip()
    if q:
        return ("openai", "https://api.groq.com/openai/v1",
                os.environ.get("AI_MODEL", "openai/gpt-oss-120b"), q)
    o = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if o:
        return ("openai", "https://api.openai.com/v1",
                os.environ.get("AI_MODEL", "gpt-4o-mini"), o)
    return None


def post(url, body, headers, timeout=90):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def parse_list(txt, n):
    if not txt:
        return None
    t = re.sub(r"^\s*```(?:json)?", "", txt.strip())
    t = re.sub(r"```\s*$", "", t).strip()
    a, b = t.find("["), t.rfind("]")
    if a < 0 or b <= a:
        return None
    try:
        arr = json.loads(t[a:b + 1])
    except Exception:
        return None
    if isinstance(arr, list) and len(arr) == n and all(isinstance(x, str) for x in arr):
        return arr
    return None


def translate(batch, prov):
    kind, base, model, key = prov
    user = json.dumps(batch, ensure_ascii=False)
    if kind == "gemini":
        url = f"{base}/models/{model}:generateContent?key={key}"
        body = {
            "systemInstruction": {"parts": [{"text": SYS}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0.15, "maxOutputTokens": 4096,
                                 "responseMimeType": "application/json"},
        }
        d = post(url, body, {"Content-Type": "application/json"})
        cand = (d.get("candidates") or [{}])[0]
        txt = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or [])
    else:
        url = f"{base}/chat/completions"
        body = {"model": model, "temperature": 0.15, "max_tokens": 4096, "stream": False,
                "messages": [{"role": "system", "content": SYS},
                             {"role": "user", "content": user}]}
        d = post(url, body, {"Content-Type": "application/json",
                             "Authorization": f"Bearer {key}"})
        ch = (d.get("choices") or [{}])[0]
        txt = ((ch.get("message") or {}).get("content") or "")
    return parse_list(txt, len(batch))


# ----------------------------------------------------------------- المصادر
def news_strings():
    """عناوين وأوصاف ونقاط الأخبار الحالية من index.html — هي المتجددة كل دورة."""
    try:
        html = open(INDEX, encoding="utf-8").read()
    except FileNotFoundError:
        return []
    out = []
    for name in ("CURATED", "SNAPSHOT"):
        m = re.search(r"^const " + name + r"=(\{.*\});[ \t]*$", html, re.M)
        if not m:
            continue
        try:
            data = json.loads(m.group(1))
        except Exception:
            continue
        for items in data.values():
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                for f in ("t", "d"):
                    v = it.get(f)
                    if isinstance(v, str):
                        out.append(v)
                for v in it.get("b") or []:
                    if isinstance(v, str):
                        out.append(v)
    return out


def ui_fragments():
    """نصوص الواجهة نفسها (نفس منطق build_i18n_en.py)."""
    try:
        sys.path.insert(0, HERE)
        from build_i18n_en import fragments  # noqa: WPS433 - إعادة استخدام منطق موجود
        fr = fragments(INDEX)
        # الأقصر أولًا: نصوص الواجهة والأزرار تسبق الجمل الطويلة النادرة
        return sorted(fr, key=lambda s: (len(s), s))
    except Exception:
        return []


def clean(s):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s


def candidates(have_ai, have_gt, have_ov):
    seen, out = set(), []
    # الأخبار أولًا (الأهم والأسرع تغيّرًا)، ثم بقية نصوص المنصة
    for s in news_strings() + ui_fragments():
        s = clean(s)
        if not s or s in seen:
            continue
        seen.add(s)
        if not AR.search(s) or len(s) < 8 or len(s) > 400:
            continue
        if s in have_ov or s in have_ai:
            continue
        out.append(s)
    return out


def main() -> int:
    prov = provider()
    if not prov:
        print("   · ترجمة en بالذكاء الاصطناعي: لا مفتاح في البيئة (GEMINI/GROQ/OPENAI) — تخطٍّ")
        return 0

    have_ai = {}
    if os.path.exists(OUT_AI):
        try:
            have_ai = json.load(open(OUT_AI, encoding="utf-8"))
        except Exception:
            have_ai = {}
    have_ov = {}
    if os.path.exists(OVR):
        try:
            have_ov = json.load(open(OVR, encoding="utf-8"))
        except Exception:
            have_ov = {}
    have_gt = {}
    if os.path.exists(MAP):
        try:
            have_gt = json.load(open(MAP, encoding="utf-8"))
        except Exception:
            have_gt = {}

    todo = candidates(have_ai, have_gt, have_ov)
    if os.environ.get("AI_DRY") == "1":
        print(f"   · مرشحون للترجمة بالذكاء: {len(todo)} (أول 5: {todo[:5]})")
        return 0
    if not todo:
        print("   · ترجمة en بالذكاء الاصطناعي: لا نصوص جديدة")
        return 0

    todo = todo[:MAX_PER_RUN]
    print(f"   · ترجمة en بالذكاء الاصطناعي: {len(todo)} نصًا عبر {prov[2]}")
    started = time.time()
    done = 0
    for i in range(0, len(todo), BATCH):
        if time.time() - started > BUDGET_S:
            print(f"   · توقّف عند حد الوقت بعد {done} نصًا")
            break
        chunk = todo[i:i + BATCH]
        res = None
        for attempt in range(2):
            try:
                res = translate(chunk, prov)
            except Exception as exc:  # noqa: BLE001 - فشل مزوّد لا يكسر الدورة
                msg = str(exc)[:140]
                print(f"   !! {type(exc).__name__}: {msg}", file=sys.stderr)
                res = None
                time.sleep(1.6 * (attempt + 1))
                continue
            if res:
                break
            time.sleep(1.2)
        if not res:
            continue
        for src, tr in zip(chunk, res):
            tr = clean(tr)
            if tr and not AR.search(tr) and tr != src:
                have_ai[src] = tr
                done += 1
        if done and done % (BATCH * 4) < BATCH:
            json.dump(have_ai, open(OUT_AI, "w", encoding="utf-8"),
                      ensure_ascii=False, indent=0)
        time.sleep(0.6)

    json.dump(have_ai, open(OUT_AI, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print(f"   · ترجمة en بالذكاء الاصطناعي: {done} نصًا جديدًا (الإجمالي {len(have_ai)})")
    try:
        import build_i18n_js
        build_i18n_js.main()
    except Exception as exc:  # noqa: BLE001
        print(f"   !! بناء قاموس en تعذّر: {type(exc).__name__}: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
