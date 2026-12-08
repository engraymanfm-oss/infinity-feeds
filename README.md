# infinity-feeds

مستودع عام صغير لسحب البيانات الثقيلة التي تقرأها المنصات — بلا أي واجهة أو كود منصة.
كل شيء هنا بيانات عامة من مصادر عامة (RSS · ESPN · AniList · IMDb) ولا أسرار ولا بريد شخصي.

## المخرجات

| الملف | المحتوى | من يحدّثه |
|---|---|---|
| `data/barca.json` | بطاقة برشلونة + المواعيد + النتائج + المباراة الجارية من ESPN | `barca.yml` كل 15 دقيقة |
| `data/news.json` | `{at, curated}` الأخبار المنسّقة لكل قسم | `news.yml` كل 3 ساعات |
| `data/news-snapshot.json` | `{at, snapshot}` أعمق لقطة لكل خلاصة | `news.yml` كل 3 ساعات |
| `data/anime-top30.json` · `data/movies-top30.json` · `data/anime-catalog.json` | كتالوجات الأنمي والأفلام | `news.yml` |
| `state.html` | حالة الجلب: بلوكات بيانات فقط (`FEEDS` · `CURATED` · `SNAPSHOT` · `BARCA_DATA` · `POSTERS` · `CLUBS`) | السكربتات |

## القراءة

    https://raw.githubusercontent.com/engraymanfm-oss/infinity-feeds/main/data/news.json
    https://raw.githubusercontent.com/engraymanfm-oss/infinity-feeds/main/data/barca.json

raw يخدم الملفات عبر Fastly مع `access-control-allow-origin: *` و`cache-control: max-age=300`،
فلا حاجة لـGitHub Pages ولا لأي إعداد إضافي.

## السكربتات

- `scripts/update_news.py` — جلب الخلاصات وترجمتها وتنسيقها (نسخة المستودع العام؛ `INDEX = state.html`).
- `scripts/build_barca.py` — ESPN → `data/barca.json` بنفس شكل `BARCA_DATA`.
- `scripts/export.py` — `state.html` → `data/news.json` · `data/news-snapshot.json` · `data/barca.json`.
- `scripts/barca_fixtures.py` · `translate_ar.py` · `build_anime_genres.py` · `build_movies_top30.py` · `build_i18n_ai.py` — مساعدات الجلب.

لا تُكتب أي مفاتيح أو أسرار هنا: كل ما يُقرأ عام ومفتوح المصدر.
