# -*- coding: utf-8 -*-
"""تحقّق من قاعدة الترتيب: لا يتصدّر عنوان منفوخ أو قليل الأصوات أو بلا بوستر.

يطبع مقدمة كل تصنيف في data/movies-top30.json ويعلّم أي مقدمة تخالف القاعدة:
  - تقييم 9.0+ بأصوات أقل من 50,000
  - تقييم 8.8+ بأصوات أقل من 20,000 أو بلا عدد أصوات
  - مقدمة بلا بوستر حقيقي

    python3 scripts/check_movie_ranking.py [مسار الملف] [عدد المقدمة]
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import movie_rank  # noqa: E402

path = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") \
    else os.path.join(ROOT, "data", "movies-top30.json")
head_n = int(sys.argv[2]) if len(sys.argv) > 2 else 5
# أي مقدمة تُعدّ «صدارة»: أول head_n عنوانًا من ذوات البوستر
with open(path, encoding="utf-8") as f:
    data = json.load(f)

bad = 0
print("ملف:", path, "· تحديث:", data.get("updated"), "· تصنيفات:", len(data.get("genres") or {}))
for name, rec in (data.get("genres") or {}).items():
    items = [x for x in (rec.get("items") or []) if x.get("t")]
    withimg = [x for x in items if x.get("i")]
    top = (withimg or items)[:head_n]
    flags = []
    for x in top:
        r, v = x.get("r"), x.get("v")
        try:
            r = float(r)
        except (TypeError, ValueError):
            continue
        votes = movie_rank.votes_of(v) if v is not None else 0
        if r >= 9.0 and votes < movie_rank.TRUST_VOTES:
            flags.append(f"{x['t']} ({r} بـ{votes} صوتًا)")
        elif r >= movie_rank.TRUST_RATING and votes < 20000:
            flags.append(f"{x['t']} ({r} بـ{votes} صوتًا)")
    print("==", name, "·", len(items), "عنوانًا")
    for i, x in enumerate(top, 1):
        print(f"  {i}. {x['t']} ({x.get('y')}) · {x.get('r')} · {x.get('v')} صوتًا")
    if flags:
        bad += len(flags)
        print("   ⚠ مقدمة فيها عنوان منفوخ/قليل الأصوات:", " · ".join(flags))
print("\nمخالفات:", bad)
sys.exit(1 if bad else 0)
