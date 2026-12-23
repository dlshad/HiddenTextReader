#!/usr/bin/env python3
"""Check the installation: make practice pages, read them, and compare with the known text.

    python scripts/selftest.py          # about two minutes

Each page has 10 hidden rows and is also tested with 2 false statements.
"""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from showthrough import UI, tr  # noqa: E402
FALSE = dict(ar=["يلتزم الموظف بالحضور إلى مقر العمل يوميا ولا يغادر المكتب دون إذن المدير",
                 "لا يجوز للمستأجر إجراء أي تعديل في الشقة قبل موافقة المالك على ذلك"],
             en=["The tenant agrees to pay the rent on the first day of every month in full",
                 "All staff must sign in at the gate and wear their badges inside the building"])


def run(script, *args):
    r = subprocess.run([sys.executable, str(HERE / script), *map(str, args)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode:
        sys.exit(f"{script} {args[0]} failed:\n{r.stdout[-800:]}\n{r.stderr[-1500:]}")
    return r.stdout


def page(folder, lang, extra, fonts=()):
    run("make_example.py", "--out", folder, "--lang", lang, *extra)
    work = folder / "work"
    run("showthrough.py", "clean", folder / "photo.jpg", "--out", work, "--direction", "ltr" if lang == "en" else "rtl")
    run("showthrough.py", "fontfit", work, "--text", folder / "front.txt", *(["--fonts", *fonts] if fonts else []))
    run("showthrough.py", "lines", work)
    clean = lambda s: " ".join(re.sub(r"[^\w\s]", "", s).split())
    true = [clean(t) for t in (folder / "truth.txt").read_text("utf-8").splitlines() if t.strip()]
    (folder / "phrases.txt").write_text("\n".join("?: " + t for t in true + FALSE[lang]), "utf-8")
    run("showthrough.py", "test", work, folder / "phrases.txt")
    res = json.loads((work / "results.json").read_text("utf-8"))
    good = [r["verdict"] == "SUPPORTED" for r in res]
    maybe = [r["verdict"].startswith("possible") for r in res]
    back = json.loads((work / "case.json").read_text("utf-8"))["mirrored"]
    n = len(true)
    return n, sum(good[:n]), sum(maybe[:n]), sum(good[n:]), back


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    other = [p.name for p in sorted((HERE.parent / "assets" / "fonts").glob("*arabic*.ttf")) if "scheherazade" not in p.name]
    todo = [(tr("Arabic, exact font not available", "عربي، والخط الأصلي غير متوفر"), "ar", [], other, 5, False),
            (tr("Arabic, on the back of the sheet", "عربي، والنص على ظهر الورقة"), "ar", ["--back"], (), 6, True),
            (tr("Arabic, print half as dark", "عربي، والأثر أخفت بمقدار النصف"), "ar", ["--strength", "5"], (), 4, False),
            (tr("English", "إنجليزي"), "en", [], (), 6, False), (tr("nothing hidden at all", "صفحة لا نص مخفياً فيها"), "ar", ["--strength", "0"], (), None, None)]
    ok = True
    if UI == "en":
        print(f"{'practice page':<34} true rows confirmed   possible   false ones confirmed")
    with tempfile.TemporaryDirectory() as t:
        for i, (name, lang, extra, fonts, least, back) in enumerate(todo):
            n, good, maybe, wrong, b = page(Path(t) / str(i), lang, extra, fonts)
            fine = wrong == 0 and (good == 0 if least is None else good >= least and b == back)
            ok &= fine
            if UI != "en":
                print(f"{name}: أُثبت {good} من {n} أسطر صحيحة، و{wrong} من عبارتين خاطئتين، والنتيجة {'سليمة' if fine else 'غير متوقعة'}", flush=True)
                continue
            print(f"{name:<34} {good:>5} of {n:<12} {maybe:>5}      {wrong:>5} of 2        {'ok' if fine else 'NOT AS EXPECTED'}", flush=True)
    print(tr("All good.", "الأداة تعمل كما يجب") if ok else
          tr("Something differs from the original results. Check library versions first.", "النتائج تختلف عن الأصل. راجع إصدارات المكتبات أولاً"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
