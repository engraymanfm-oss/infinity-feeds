# -*- coding: utf-8 -*-
"""قاعدة ترتيب الأفلام الموحّدة — تمنع تصدّر التقييمات المنفوخة والأصوات القليلة.

المشكلة: الترتيب الخام بتقييم IMDb (`r`) يرفع عنوانًا بتقييم 9.1 من 8 آلاف صوت
فوق كلاسيكية بـ 8.6 من مليوني صوت، فيتصدّر «Johanne Sacreblu» (8,672 صوتًا)
و«The Chaos Class» و«Ramayana» مقدمة الكتالوج.

الدرجة الواحدة التي نرتّب بها = ثلاث خطوات:

1) سقف التقييم بحسب الأصوات — التقييم العالي يحتاج جمهورًا حقيقيًا:
       50,000 صوت أو أكثر   → بلا سقف (9.0+ مسموح)
       20,000 – 49,999       → سقف 8.7
       10,000 – 19,999       → سقف 8.4
       أقل من 10,000          → سقف 8.0
   وعنوان بلا عدد أصوات موثّق (null) يُعامل كـ 10,000 صوت، فلا يتصدّر أبدًا.

2) ترتيب IMDb المرجّح (Bayesian) على التقييم المسقوف:
       WR = (v/(v+m))·R' + (m/(v+m))·C        حيث C = 6.9
   وm متوسط أصوات النوع في المولّد، و25,000 في الترتيب الموحّد (الواجهة).

3) البوستر الحقيقي أولًا: عنوان بلا بوستر ينزل خلف من له بوستر — ولا يُحذف
   من الكتالوج ولا يخرج من التصنيف، فقط لا يتصدّر.

النتيجة: المقدمة أعمال حقيقية موثّقة، والعناوين المنفوخة تبقى في الكتالوج
بترتيبها المستحق. لا حذف ولا سقف على عدد العناصر.
"""

BAYES_C = 6.9            # متوسط تقييم IMDb التقريبي لكل الأفلام
BAYES_M = 25000          # متوسط الأصوات المرجعي في الترتيب الموحّد
UNKNOWN_VOTES = 10000    # عنوان بلا عدد أصوات موثّق
VOTE_CAPS = ((50000, 10.0), (20000, 8.7), (10000, 8.4))
CAP_FLOOR = 8.0
TRUST_RATING = 8.8       # من هنا يشترط حد الأصوات حتى لا يتصدّر
TRUST_VOTES = 50000      # الأصوات المطلوبة لتقييم 9.0+ في المقدمة


def votes_of(v):
    """عدد الأصوات كعدد صحيح؛ المجهول أو غير الصالح = UNKNOWN_VOTES."""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return UNKNOWN_VOTES
    return n if n > 0 else UNKNOWN_VOTES


def vote_cap(v):
    """أعلى تقييم يُسمح له بالتصدّر عند هذا العدد من الأصوات."""
    v = votes_of(v)
    for floor_votes, cap in VOTE_CAPS:
        if v >= floor_votes:
            return cap
    return CAP_FLOOR


def eff_rating(r, v):
    """التقييم بعد سقف الأصوات — هو ما يُرتَّب عليه، لا التقييم المعروض."""
    try:
        r = float(r)
    except (TypeError, ValueError):
        return 0.0
    if r <= 0:
        return 0.0
    return min(r, vote_cap(v))


def weighted(r, v, m=BAYES_M):
    """ترتيب IMDb المرجّح على التقييم المسقوف."""
    v = votes_of(v)
    m = m or BAYES_M
    rr = eff_rating(r, v)
    if rr <= 0:
        return -1.0
    return (v / (v + m)) * rr + (m / (v + m)) * BAYES_C


def score(r, v, m=BAYES_M):
    """الدرجة التي نرتّب بها (أعلى = أفضل)."""
    return weighted(r, v, m)


def sort_key(r, v, has_poster=True, m=BAYES_M):
    """مفتاح ترتيب تصاعدي: بوستر حقيقي أولًا، ثم الدرجة، ثم الأصوات."""
    return (0 if has_poster else 1, -score(r, v, m), -votes_of(v))


def item_key(item, m=BAYES_M):
    """نفس المفتاح على عنصر كتالوج (dict) فيه r وv وi."""
    if not isinstance(item, dict):
        return (2, 0, 0)
    return sort_key(item.get("r"), item.get("v"), bool(item.get("i")), m)


def is_capped(r, v):
    """هل خُفض تقييمه بسبب قلة الأصوات؟ (للتحقق والتقارير)"""
    try:
        r = float(r)
    except (TypeError, ValueError):
        return False
    return r > vote_cap(v)


def add_script_dir_to_path():
    """تسهيل الاستيراد من سكربتات تعمل خارج مجلد scripts."""
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
