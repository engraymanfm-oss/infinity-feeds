# -*- coding: utf-8 -*-
"""إعادة ترتيب `data/movies-top30.json` بالقاعدة المشتركة — بلا شبكة وبلا حذف.

يفيد حين تكون القائمة بُنيت قديمًا (ترتيب خام بالتقييم أو متوسط أصوات صغير)،
فنعيد ترتيب كل تصنيف في مكانه: بوستر حقيقي أولًا، ثم الدرجة المسقوفة المرجّحة
(`movie_rank`)، ثم عدد الأصوات. لا يُحذف عنوان ولا يُضاف ولا يُغيَّر أي حقل
غير الترتيب.

التشغيل:
    python3 scripts/rerank_movies.py            # البيانات المحلية
    python3 scripts/rerank_movies.py --dry-run  # اطبع المقدمة قبل/بعد فقط
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import movie_rank  # noqa: E402

OUT = os.path.join(ROOT, "data", "movies-top30.json")
HEAD = 8


def genre_priors():
    """متوسط الأصوات m لكل نوع من مولّد الأفلام نفسه (وإلا الافتراضي)."""
    try:
        import build_movies_top30 as B
    except Exception:  # noqa: BLE001
        return {}
    return {g[0]: g[4] for g in B.GENRES}


def head(items, n=HEAD):
    return [(x.get("t"), x.get("r"), x.get("v")) for x in items[:n]]


def main():
    dry = "--dry-run" in sys.argv
    with open(OUT, encoding="utf-8") as f:
        data = json.load(f)
    genres = data.get("genres") or {}
    priors = genre_priors()
    moved = 0
    for name, rec in genres.items():
        items = rec.get("items") or []
        if not items:
            continue
        before = head(items)
        m = priors.get(name) or movie_rank.BAYES_M
        items = sorted(items, key=lambda x: movie_rank.item_key(x, m))
        after = head(items)
        if after != before:
            moved += 1
            print("·", name)
            for b, a in zip(before, after):
                if b != a:
                    print("    كان:", b, "\n    صار:", a)
        rec["items"] = items
        rec["withPoster"] = sum(1 for x in items if x.get("i"))
        rec["withRT"] = sum(1 for x in items if x.get("rt") is not None)
    print("تصنيفات أُعيد ترتيبها:", moved, "من", len(genres))
    if dry:
        print("(تجريبي — لم يُكتب الملف)")
        return
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("حُفظ", OUT, os.path.getsize(OUT), "بايت")


if __name__ == "__main__":
    main()
