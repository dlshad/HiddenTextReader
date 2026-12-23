<div dir="rtl">

# شكر وتقدير

بُنيت هذه الأداة على عمل كثيرين. نذكر هنا كل ما استُخدم فيها وفي تطويرها، مع رخص ما تعمل به الأداة أو ما يُرفق معها.

## المساهمون

- **[Fettah](https://github.com/mhd-fettah)**: أصلح توقف الأداة عند طباعة النص العربي على ويندوز، واختبرها على ويندوز 11 ([طلب الدمج رقم 1](https://github.com/dlshad/HiddenTextReader/pull/1)).

## المكتبات التي تعمل بها الأداة

| المكتبة | دورها | الرخصة |
|---|---|---|
| [Python](https://www.python.org) | لغة البرمجة | PSF |
| [NumPy](https://numpy.org) | الحسابات | BSD-3-Clause |
| [SciPy](https://scipy.org) | مطابقة الكلمات مع الأثر | BSD-3-Clause |
| [OpenCV](https://opencv.org) و[opencv-python](https://github.com/opencv/opencv-python) | معالجة الصور | Apache-2.0 |
| [HarfBuzz](https://harfbuzz.github.io) و[uharfbuzz](https://github.com/harfbuzz/uharfbuzz) | وصل الحروف العربية | MIT وApache-2.0 |
| [FreeType](https://freetype.org) و[freetype-py](https://github.com/rougier/freetype-py) | رسم الحروف | FTL وBSD |

لا يحتوي المستودع على هذه المكتبات، بل تُنزَّل عند التثبيت.

## الخطوط المرفقة

جميعها برخصة SIL Open Font License 1.1، ونصوص الرخص في المجلد <code dir="ltr">assets/fonts/licences/</code>.

| الخط | أصحابه |
|---|---|
| Amiri | The Amiri Project Authors |
| IBM Plex Sans Arabic | IBM |
| Liberation Sans وLiberation Serif | Google وRed Hat |
| Markazi Text | The Markazi Text Project Authors |
| Mirza | KB-Studio وLasse Fister وEduardo Tunni |
| Noto Naskh Arabic وNoto Sans Arabic | The Noto Project Authors |
| Scheherazade New | SIL Global |
| Vazirmatn | The Vazirmatn Project Authors |

وصلت معظم هذه الخطوط عبر مشروع [Fontsource](https://fontsource.org).

## النصوص التي بُنيت منها إحصاءات الكلمات

| المصدر | أصحابه | الرخصة |
|---|---|---|
| [SANAD](https://doi.org/10.17632/57zpx667y9.2)، مقالات إخبارية عربية | Omar Einea وAshraf Elnagar وRidhwan Al-Debsi | CC BY 4.0 |
| [Qatar-Legal-Arabic](https://huggingface.co/datasets/ymoslem/Qatar-Legal-Arabic)، نصوص قانونية | ymoslem | CC BY-NC 4.0 |

أُخذت نسخة SANAD من [ARBML](https://huggingface.co/datasets/arbml/SANAD). ملف الإحصاءات نفسه برخصة CC BY-NC 4.0، والتفاصيل في [رخصة البيانات](assets/LICENSE-DATA.md).

## ما استُخدم أثناء التطوير

لا يعتمد تشغيل الأداة على ما يلي، ولا يحتوي المستودع على أي منه.

- **الذكاء الاصطناعي:** كتب [Claude](https://claude.ai) من شركة Anthropic الشيفرة والدليل، بتوجيه من صاحب المشروع.
- **نموذج لغوي جُرّب ثم استُبعد:** [AraGPT2](https://huggingface.co/aubmindlab/aragpt2-base)، من عمل Wissam Antoun وFady Baly وHazem Hajj، 2021.
- **نصوص جُرّبت ثم استُبعدت لعدم وضوح حقوقها:** [Arabic_News](https://huggingface.co/datasets/arbml/Arabic_News)، و[aljazeera-news-arabic](https://huggingface.co/datasets/Skiittoo/aljazeera-news-arabic)، و[arabic-legal-documents-and-verified-forms](https://huggingface.co/datasets/Sukuna404/arabic-legal-documents-and-verified-forms).
- **الخطوط والنصوص:** [fontTools](https://github.com/fonttools/fonttools)، و[Brotli](https://github.com/google/brotli)، و[cairo](https://www.cairographics.org) و[cairocffi](https://github.com/Kozea/cairocffi)، و[wordfreq](https://github.com/rspeer/wordfreq).
- **البيانات والنماذج:** [Hugging Face](https://huggingface.co) ومكتبتا [safetensors](https://github.com/huggingface/safetensors) و[tokenizers](https://github.com/huggingface/tokenizers)، و[Apache Arrow](https://arrow.apache.org).
- **الصور والدليل:** [Playwright](https://playwright.dev)، و[Chromium](https://www.chromium.org)، و[Pillow](https://python-pillow.org)، و[Python-Markdown](https://python-markdown.github.io).
- **البناء:** [GCC](https://gcc.gnu.org).

إذا فاتنا ذكر أحد، فافتح تذكرة وسنضيفه.

</div>
