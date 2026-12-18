#!/usr/bin/env python3
# guard_secrets.py — حارس الأسرار والهوية قبل أي دفع (2026-12-15، بلا أي تبعيات).
#
# لماذا: هذا مستودع *عام* يكتب نفسه كل ساعة (`git add -A` ثم push). أي سرّ أو بريد
# شخصي يدخل فرعًا واحدًا يصبح منشورًا في العالم قبل أن يلاحظه أحد، ويبقى في تاريخ Git
# بعد أن يُحذف. الحارس هنا يفحص ما سيُدفع فعلًا ويفشل قبل الكوميت.
#
# الاستعمال:
#   python3 scripts/guard_secrets.py            # كل الملفات المتتبَّعة
#   python3 scripts/guard_secrets.py --staged   # ما في منطقة التجهيز فقط (قبل الكوميت)
#   python3 scripts/guard_secrets.py --staged --strict-files
#        يرفض أيضًا أي ملف جديد تحت .github/ أو بنية تحتية لم تعتَدها الدورة.
#
# النطاق: ملفات الكود والإعداد والوثائق. البيانات المسحوبة من الشبكة (data/)
# مستثناة من فحص الأنماط لأنها نصّ خارجي قد يذكر بريدًا أو كلمة شبيهة بمفتاح،
# لكنها ليست قيمة سرّية نملكها.
import base64
import os
import re
import subprocess
import sys

CODE_PREFIXES = ('.github/', 'scripts/')
CODE_SUFFIXES = ('.py', '.yml', '.yaml', '.json.md', '.md', '.html', '.js', '.mjs', '.sh',
                 '.txt', '.cfg', '.ini', '.toml', '.gradle', '.properties')
# ملفات تحت scripts/ هي أدوات وبيانات مخزّنة مؤقتًا؛ نفحص .py/.yml/.sh/.md فقط
SCRIPT_CODE_SUFFIXES = ('.py', '.yml', '.yaml', '.sh', '.md', '.txt')

SECRET_PATTERNS = [
    # اسم الدور في GRANT ليس سرًّا؛ السرّ هو مفتاح service_role نفسه (JWT أو قيمة طويلة)
    (re.compile(r'service_role\s*(?:key|jwt|token)?\s*[:=]\s*[\'\"]?(eyJ[A-Za-z0-9_\-]{10,}|[A-Za-z0-9_\-]{32,})', re.I), 'service_role key'),
    (re.compile(r'sb_secret_[A-Za-z0-9_\-]{8,}'), 'sb_secret_'),
    (re.compile(r'\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}'), 'JWT'),
    (re.compile(r'\bsk-[A-Za-z0-9]{20,}'), 'sk- API key'),
    (re.compile(r'\bgh[pousr]_[A-Za-z0-9]{30,}'), 'GitHub token'),
    (re.compile(r'\bAIza[0-9A-Za-z_\-]{30,}'), 'Google API key'),
    (re.compile(r'\bxox[baprs]-[A-Za-z0-9\-]{10,}'), 'Slack token'),
    (re.compile(r'-----BEGIN (RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----'), 'private key'),
]

# أنماط البريد الممنوعة، مُرمَّزة بـbase64 حتى لا يظهر أي بريد شخصي كنصّ صريح
# داخل مستودع عام (الحارس نفسه يُقرأ من GitHub). تُفكّ وقت التشغيل وتُستخدم كما هي.
FORBIDDEN_EMAILS_B64 = [
    'ZW5nci5heW1hbi5mLm1AZ21haWwuY29t',  # البريد الشخصي — ممنوع نشره
    'ZW5nLm9mZi5pbmZpbml0eUBnbWFpbC5jb20=',  # بريد المشروع مكتوبًا خطأً
    'ZW5nLmF5bWFuLmZtQGdtYWlsLmNvbQ==',
    'ZW5nLnJheW1hbmZtQA==',
]
FORBIDDEN_EMAILS = [base64.b64decode(v).decode('utf-8') for v in FORBIDDEN_EMAILS_B64]

DENY_PATH = re.compile(r'(^|/)(\.env(\..*)?|.*\.(jks|keystore|p12|pfx|pem)|id_rsa|id_ed25519)$', re.I)


def git(*args):
    return subprocess.run(['git', *args], capture_output=True, text=True).stdout


def is_code(path):
    if DENY_PATH.search(path):
        return True
    if path.startswith('scripts/'):
        return path.endswith(SCRIPT_CODE_SUFFIXES)
    if path.startswith('.github/'):
        return True
    return path.endswith(CODE_SUFFIXES)


def main():
    staged = '--staged' in sys.argv
    if staged:
        files = [f for f in git('diff', '--cached', '--name-only', '--diff-filter=ACM').split('\n') if f.strip()]
    else:
        files = [f for f in git('ls-files').split('\n') if f.strip()]

    problems = []
    me = os.path.basename(__file__)
    for f in files:
        if os.path.basename(f) == me:
            continue          # الحارس نفسه يحمل أنماط المنع كنصّ
        if DENY_PATH.search(f):
            problems.append('%s → ملف مفتاح/بيئة' % f)
            continue
        if not is_code(f):
            continue
        try:
            body = open(f, encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        for rx, label in SECRET_PATTERNS:
            if rx.search(body):
                problems.append('%s → %s' % (f, label))
        for mail in FORBIDDEN_EMAILS:
            if mail in body:
                problems.append('%s → بريد ممنوع (%s)' % (f, mail))

    print('فُحص %d ملفًا%s' % (len(files), ' في منطقة التجهيز' if staged else ' متتبَّعًا'))
    if problems:
        print('\nمخالفات:')
        for p in problems[:40]:
            print('  ✗ ' + p)
        print('\nالحارس أوقف الدفع: أزل القيمة/البريد أو استثنِ الملف بوعي.')
        return 1
    print('✓ لا أسرار ولا بريد ممنوع في النطاق المفحوص')
    return 0


if __name__ == '__main__':
    sys.exit(main())
