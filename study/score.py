#!/usr/bin/env python3
"""Score the readings of the hidden text against the printed text of the hidden sheet.

    python study/score.py                       every folder in readings/, compared
    python study/score.py readings/last         one folder, photo by photo

A reading is a text file named after its photo. Plain words count as claims, words in
[brackets] as guesses, [unreadable] as nothing. Needs only Python, no packages.
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHEETS = json.loads((HERE / "sheets.json").read_text("utf-8"))
PHOTOS = json.loads((HERE / "photos.json").read_text("utf-8"))
VERSIONS = ["original", "round-one", "round-two", "last"]


def norm(word):
    """Same letter forms, no vowel marks, no punctuation, Western digits."""
    word = re.sub("[\u064b-\u0652\u0640\u200e\u200f]", "", word.lower())
    word = re.sub("[أإآ]", "ا", word).replace("ى", "ي").replace("ة", "ه")
    word = word.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    return re.sub(r"[^\w]|_", "", word)


def words(text):
    return [w for w in map(norm, text.split()) if w]


def printed(sheet):
    """Everything printed on a sheet: its lines, the signature line and the footer."""
    s = SHEETS[str(sheet)]
    sign = "First party Second party" if s["lang"] == "en" else "توقيع الطرف الأول توقيع الطرف الثاني"
    return words(" ".join(s["lines"] + [sign, f"Sample template - sheet {sheet}"]))


def parse(text):
    """[(word, is it a guess)]"""
    out = []
    for row in text.splitlines():
        row = re.sub(r"^\s*(L\d+|line \d+)\s*[:.-]\s*", "", row, flags=re.I)
        for k, part in enumerate(re.split(r"[\[\]]", row)):
            if k % 2 and re.search(r"unreadable|illegible|غير مقروء", part, re.I):
                continue
            out += [(w, bool(k % 2)) for w in words(part)]
    return out


def match(a, b):
    """Words of a found in b in the same order (longest common word order).
    A word shorter than six letters counts only next to another match."""
    n, m = len(a), len(b)
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = best[i + 1][j + 1] + 1 if a[i] == b[j] else max(best[i + 1][j], best[i][j + 1])
    i = j = 0
    hit = {}
    while i < n and j < m:
        if a[i] == b[j]:
            hit[i] = j
            i, j = i + 1, j + 1
        elif best[i + 1][j] >= best[i][j + 1]:
            i += 1
        else:
            j += 1
    def near(i):
        return any(i + d in hit and abs(hit[i + d] - hit[i]) <= 2 for d in (-2, -1, 1, 2))
    return [i for i in hit if near(i) or len(a[i]) >= 6]


def score(text, sheet):
    """Counts of one reading; sheet is None when nothing is behind the page."""
    got = parse(text)
    truth = printed(sheet) if sheet else []
    hit = match([w for w, _ in got], truth)
    right = sum(not got[i][1] for i in hit)
    return dict(words=len(truth), right=right, invented=sum(not g for _, g in got) - right,
                guesses=sum(g for _, g in got), guesses_right=sum(got[i][1] for i in hit))


def read_folder(folder):
    return {n: score((folder / f"{n}.txt").read_text("utf-8-sig"), p["rear"])
            for n, p in PHOTOS.items() if (folder / f"{n}.txt").exists()}


def total(scores, photos=None):
    rows = [s for n, s in scores.items() if photos is None or n in photos]
    return {k: sum(r[k] for r in rows) for k in ("words", "right", "invented", "guesses", "guesses_right")}


def compare(all_scores):
    lang = {n: p["rear"] and SHEETS[str(p["rear"])]["lang"] for n, p in PHOTOS.items()}
    groups = {
        "All photos": list(PHOTOS),
        "Light behind the page": [n for n, p in PHOTOS.items() if p["light"]],
        "On the desk, Arabic behind": [n for n, p in PHOTOS.items() if not p["light"] and lang[n] == "ar"],
        "On the desk, English behind": [n for n, p in PHOTOS.items() if not p["light"] and lang[n] == "en"],
        "Blank sheet behind": [n for n in PHOTOS if not lang[n]],
    }
    for name, photos in groups.items():
        print(f"{name} ({len(photos)} photos)")
        for version, scores in all_scores.items():
            t = total(scores, photos)
            share = f" = {100 * t['right'] / t['words']:4.1f} %" if t["words"] else ""
            print(f"  {version:<10} right {t['right']:>3} of {t['words']}{share}   invented {t['invented']:>2}"
                  f"   guesses right {t['guesses_right']} of {t['guesses']}")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) > 1:
        for folder in map(Path, sys.argv[1:]):
            scores = read_folder(folder if folder.exists() else HERE / folder)
            print(folder)
            for n, s in scores.items():
                print(f"  {n}  right {s['right']:>3} of {s['words']:<3}  invented {s['invented']:>2}"
                      f"  guesses right {s['guesses_right']} of {s['guesses']}")
            t = total(scores)
            print(f"  total   right {t['right']} of {t['words']}  invented {t['invented']}")
    else:
        compare({v: read_folder(HERE / "readings" / v) for v in VERSIONS})
