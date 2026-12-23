#!/usr/bin/env python3
"""Make a practice photo: a printed page with a second page showing faintly through it.

    python make_example.py --out practice                 # Arabic
    python make_example.py --out practice --lang en       # English
    python make_example.py --out practice --back          # hidden text on the back (mirrored)

Because the hidden text is known, this is the way to check that the tool works on your
machine, and to see how faint a trace can get before it stops being readable (--strength).
Everything in the example is invented.
"""
import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from showthrough import PAD, Font, find_font, tr, utf8_output, write_image

TEXT = dict(
    ar=dict(rtl=True, front_font="scheherazade-new-arabic-500-normal.ttf", hidden_font="scheherazade-new-arabic-500-normal.ttf",
            size=36., front="""مكتبة الواحة العامة
يسر إدارة المكتبة أن تعلن عن بدء برنامجها الشتوي للقراءة والأنشطة الثقافية
ابتداء من يوم الأحد القادم، وذلك في القاعة الرئيسية من الساعة الرابعة عصرا
حتى الساعة الثامنة مساء. يشمل البرنامج ورشات لتعليم الخط العربي والرسم،
وأمسيات شعرية يشارك فيها عدد من الكتاب، ومسابقة في القصة القصيرة للأطفال
واليافعين. المشاركة مجانية ومفتوحة أمام جميع سكان المدينة، ويمكن التسجيل
عبر مكتب الاستقبال أو من خلال الاتصال برقم المكتبة خلال أوقات الدوام.
نرجو من الراغبين في الحضور الوصول قبل الموعد بربع ساعة، مع المحافظة على
هدوء القاعة وعدم إدخال الأطعمة والمشروبات إليها.
وتفضلوا بقبول فائق الاحترام والتقدير.
مديرة المكتبة""", hidden="""نموذج استعارة أجهزة
أقر أنا الموقع أدناه باستلام جهاز العرض من قسم الوسائط في المكتبة بحالة جيدة
وأتعهد بإعادته خلال سبعة أيام من تاريخ الاستلام، مع جميع ملحقاته وكابلاته.
يستخدم الجهاز لأغراض تعليمية فقط، ولا يجوز إعارته إلى شخص آخر أو نقله خارج
المدينة دون موافقة خطية مسبقة من إدارة المكتبة. في حال حدوث أي عطل أو ضرر
يلتزم المستعير بإبلاغ القسم فورا، ويتحمل تكاليف الإصلاح إذا كان الضرر ناتجا
عن سوء الاستخدام. يحق للإدارة طلب إعادة الجهاز قبل انتهاء المدة إذا دعت
الحاجة إلى ذلك، كما يحق لها رفض أي طلب جديد من مستعير تأخر في الإعادة.
تحتفظ المكتبة بنسخة من هذا النموذج، ويحصل المستعير على نسخة ثانية منه.
الاسم والتوقيع"""),
    en=dict(rtl=False, front_font="LiberationSerif-Regular.ttf", hidden_font="LiberationSerif-Regular.ttf",
            size=30., front="""Oasis Public Library
We are pleased to announce that our winter reading programme begins next
Sunday in the main hall, from four in the afternoon until eight in the evening.
The programme includes workshops on drawing and handwriting, poetry
evenings with local authors, and a short story contest for children and
teenagers. Taking part is free and open to everyone who lives in the city.
You can register at the front desk or by calling the library during opening
hours. Please arrive fifteen minutes early, keep the hall quiet, and leave
food and drinks outside.
Yours sincerely,
Director of the Library""", hidden="""Equipment loan form
I confirm that I have received the projector from the media department in
good condition, and I promise to return it within seven days together with
all of its cables. The projector may only be used for teaching, and it must
not be lent to another person or taken out of the city without written
permission from the library. If any fault or damage occurs, the borrower
will inform the department at once and pay for repairs caused by misuse.
The library may ask for the projector back before the end of the loan, and
may refuse new requests from borrowers who return equipment late.
Name and signature"""))


PHRASES = dict(ar="""L2: أقر أنا الموقع أدناه باستلام جهاز العرض من قسم الوسائط في المكتبة بحالة جيدة
?: يستخدم الجهاز لأغراض تعليمية فقط ولا يجوز إعارته إلى شخص آخر أو نقله خارج
?: الاسم والتوقيع
L7: لا يجوز للمستأجر إجراء أي تعديل في الشقة قبل موافقة المالك على ذلك
""", en="""L2: I confirm that I have received the projector from the media department in
?: good condition and I promise to return it within seven days together with
?: Name and signature
L7: The tenant agrees to pay the rent on the first day of every month in full
""")


def set_text(font, rows, w, h, left, right, top, step, rtl):
    """Draw justified rows of text; returns darkness 0-1 and each row's baseline."""
    page, bases = np.zeros((h, w), np.float32), []
    clean = lambda t: "".join(c for c in t if font.covers(c))
    rows = [[clean(t) for t in r.split()] for r in rows]
    while True:                                 # shrink until the fullest row has normal spaces
        space = .115 * font.size
        if all(sum(.5 * font.width(t) for t in r) + space * (len(r) - 1) <= right - left for r in rows):
            break
        font.size *= .98
        font.changed()
    for i, words in enumerate(rows):
        base = top + i * step
        size = [.5 * font.width(t) for t in words]
        full = right - left
        gap = (full - sum(size)) / max(1, len(words) - 1)
        if gap > 2.2 * space or i == 0:        # title and short last rows are not stretched
            gap = space
        x = right if rtl else left
        if i == 0:
            x = (left + right) / 2 + (sum(size) + gap * (len(words) - 1)) / 2 * (1 if rtl else -1)
        up, down = int(font.size * .8), int(font.size * .45)
        for t, s in zip(words, size):
            pic = font.draw(t, up=up, down=down)
            at = (x - s if rtl else x) - PAD
            m = np.float32([[1, 0, at], [0, 1, base - up]])
            page = np.maximum(page, cv2.warpAffine(pic, m, (w, h)))
            x += -(s + gap) if rtl else s + gap
        bases.append(base)
    return page, bases


def main():
    utf8_output()
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--out", default="practice")
    a.add_argument("--lang", choices=sorted(TEXT), default="ar")
    a.add_argument("--strength", type=float, default=10., help=tr("darkness of the hidden print, in grey levels", "قوة أثر النص المخفي"))
    a.add_argument("--blur", type=float, default=1.1)
    a.add_argument("--noise", type=float, default=2.2)
    a.add_argument("--quality", type=int, default=85, help=tr("JPEG quality of the photo", "جودة الصورة"))
    a.add_argument("--tilt", type=float, default=.7, help=tr("degrees", "زاوية الميلان"))
    a.add_argument("--back", action="store_true", help=tr("put the hidden text on the back of the sheet", "وضع النص على ظهر الورقة"))
    a.add_argument("--seed", type=int, default=7)
    a.add_argument("--ui", choices=("ar", "en"), help=argparse.SUPPRESS)
    a = a.parse_args()
    t, out, rng = TEXT[a.lang], Path(a.out), np.random.default_rng(a.seed)
    out.mkdir(parents=True, exist_ok=True)
    w, h = 960, 1280
    front, hidden = t["front"].split("\n"), t["hidden"].split("\n")
    f1 = Font(find_font(t["front_font"]), size=t["size"] * 2)
    f2 = Font(find_font(t["hidden_font"]), size=t["size"] * 2)
    top, _ = set_text(f1, front, w, h, 60, 900, 150, 78, t["rtl"])
    low, base = set_text(f2, hidden, w, h, 75, 885, 118, 69, t["rtl"])
    if a.back:
        low = low[:, ::-1]
    low = cv2.GaussianBlur(low, (0, 0), a.blur)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    light = 205 - 22 * (yy / h) - 12 * np.abs(xx / w - .45)
    grain = cv2.GaussianBlur(rng.normal(0, 1, (h, w)).astype(np.float32), (0, 0), 2.5)
    y = light - a.strength * low + 2. * grain / grain.std() * .6
    y = y * (1 - .86 * cv2.GaussianBlur(top, (0, 0), .7))
    img = np.dstack([y * .86, y * .93, y]).astype(np.float32)
    m = cv2.getRotationMatrix2D((w / 2, h / 2), a.tilt, 1)
    img = cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    img = np.clip(img + rng.normal(0, a.noise, img.shape), 0, 255).astype(np.uint8)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, a.quality])
    buf.tofile(str(out / "photo.jpg"))
    (out / "front.txt").write_text("\n".join(f"F{i}: {r}" for i, r in enumerate(front, 1)) + "\n", "utf-8")
    (out / "phrases.txt").write_text(PHRASES[a.lang], "utf-8")
    (out / "truth.txt").write_text("\n".join(hidden) + "\n", "utf-8")
    (out / "truth.json").write_text(json.dumps(dict(baselines=base, text=hidden, tilt=a.tilt), ensure_ascii=False), "utf-8")
    print(tr(f"Wrote {out/'photo.jpg'}, front.txt and truth.txt (the hidden text)", f"أُنشئت صورة التدريب: {out/'photo.jpg'}، والنص المخفي الصحيح في: {out/'truth.txt'}"))


if __name__ == "__main__":
    main()
