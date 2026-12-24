#!/usr/bin/env python3
"""showthrough: read text from a second sheet that shows faintly through a printed page.

The trace of the second sheet is far too weak for normal OCR. So instead of asking
"what letters are these?", the tool draws candidate wording in a font like the printed one,
lays it over the trace, and scores how well it fits. Parts covered by the front print are
ignored. Every reading is then tested against wording that should NOT fit.

Typical run
    python showthrough.py clean photo.jpg --out work
    python showthrough.py fontfit work --text front.txt
    python showthrough.py lines work
    python showthrough.py read work --line L3
    python showthrough.py test work phrases.txt
    python showthrough.py picture work

Run any command with -h for its options. Positions are pixels in work/page.png.
"""
from __future__ import annotations

import argparse
import functools
import heapq
import io
import itertools
import json
import math
import os
import random
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import zlib
from pathlib import Path

import cv2
import freetype
import numpy as np
import uharfbuzz as hb
from scipy import fft as sfft

ASSETS = Path(__file__).resolve().parent.parent / "assets"

# Messages are in Arabic by default. For English, add --ui en or set SHOWTHROUGH_UI=en.
UI = os.environ.get("SHOWTHROUGH_UI", "ar").lower()
if "--ui" in sys.argv[:-1]:
    UI = sys.argv[sys.argv.index("--ui") + 1].lower()


def tr(en, ar):
    return en if UI == "en" else ar


def utf8_output():
    """Print Arabic safely where the default encoding lacks it, such as captured output on Windows."""
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")


VERDICT_AR = {"SUPPORTED": "مدعوم", "words fit, order unclear": "الكلمات مطابقة والترتيب غير مؤكد",
              "possible, not proven": "محتمل غير مثبت", "NOT supported": "غير مدعوم"}


def verdict_name(v):
    return tr(v, VERDICT_AR.get(v, v))

# Matching runs at half the page resolution. These sizes assume the page has been scaled so
# that a tall letter (alef, or H) is LETTER pixels high; `fontfit` does that scaling.
LETTER = 28.5
UP, DOWN, PAD = 28, 16, 6            # window rows above/below the baseline, side padding
ROWS = UP + DOWN
MAX_ENLARGE = 3.                     # beyond this the letter size was misread; good photos needed up to 2.9
BLUR = 1.5                           # softness of the drawn wording (half-resolution pixels)
STRETCH = ((1.0, 0.0), (0.94, 0.5), (1.06, 0.5))   # word widths tried, and their penalty
CHANNELS = np.array([.2, .5, .3], np.float32)      # blue, green, red weights


# ------------------------------------------------------------------ files
def read_image(path):
    """cv2.imread that also copes with non-English file names on Windows."""
    data = np.fromfile(str(path), np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        sys.exit(tr(f"Can't read {path} as an image", f"تعذّر فتح الصورة: {path}"))
    return img


def write_image(path, img):
    ok, buf = cv2.imencode(Path(path).suffix, img)
    if not ok:
        sys.exit(tr(f"Can't write {path}", f"تعذّر حفظ الملف: {path}"))
    buf.tofile(str(path))


def load_case(folder):
    return json.loads((Path(folder) / "case.json").read_text("utf-8-sig"))


def save_case(folder, case):
    (Path(folder) / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=1), "utf-8")


# ------------------------------------------------------------------ drawing words
MARKS = re.compile("[\u064b-\u0652\u0670\u0640]")      # Arabic vowel marks and stretching line
NUMBERS = re.compile(r"\d+(?:[.,/:\u066b\u066c]\d+)*|\D+")   # splits text into numbers and the rest


def core(word):
    """The word without the punctuation around it."""
    return word.strip("().,\u060c:;\u061b\u00ab\u00bb\"'!?\u061f") or word


SPARE = "LiberationSerif-Regular.ttf"


class Font:
    """Shapes text with HarfBuzz and draws it with FreeType, with adjustable letter widths."""
    REF = 64

    def __init__(self, path, size=48.0, vs=1.0, delta=None):
        self.path = Path(path)
        self.size, self.vs = float(size), float(vs)
        self.delta = {int(k): float(v) for k, v in (delta or {}).items()}
        data = self.path.read_bytes()          # both libraries fail on non-English paths on Windows
        self.face = freetype.Face(io.BytesIO(data))
        self.face.set_char_size(self.REF * 64)
        self.upm = self.face.units_per_EM
        self.hb = hb.Font(hb.Face(hb.Blob(data)))
        self.shape = functools.lru_cache(maxsize=60000)(self._shape)
        self._bitmaps = {}

    def _shape(self, text):
        # numbers inside right-to-left text still run left to right, so they are shaped apart
        rtl, out, u = re.search("[\u0590-\u08ff]", text), [], self.upm
        for part in reversed(NUMBERS.findall(text)) if rtl else [text]:
            buf = hb.Buffer()
            buf.add_str(part)
            buf.guess_segment_properties()
            if rtl:
                buf.direction = "ltr" if part[0].isdigit() else "rtl"
            hb.shape(self.hb, buf)
            if part[0].isdigit() and self.path.name != SPARE and not all(i.codepoint for i in buf.glyph_infos):
                # most Arabic fonts lack 0-9: borrow them, as tall as alef, under negative glyph numbers
                f, k = self.spare()
                out += [(-g, a * k, x * k, y * k) for g, a, x, y in f.shape(part)]
                continue
            out += [(i.codepoint, p.x_advance / u, p.x_offset / u, p.y_offset / u)
                    for i, p in zip(buf.glyph_infos, buf.glyph_positions)]
        return tuple(out)

    @functools.lru_cache(maxsize=None)
    def spare(self):
        """A font with 0-9, and how much larger its letters must be drawn."""
        f, me = Font(ASSETS / "fonts" / SPARE), Font(self.path)
        return f, me.letter_height() / f.letter_height()

    def covers(self, text):
        return all(g for g, *_ in self.shape(text))

    def width(self, text):
        """Width in page pixels."""
        return self.size * sum(a * (1 + self.delta.get(g, 0)) for g, a, _, _ in self.shape(text))

    def changed(self):
        self._bitmaps.clear()

    def _bitmap(self, g, frac, yq):
        key = (g, frac, yq)
        if key not in self._bitmaps:
            face, k = (self.face, 1.) if g >= 0 else (self.spare()[0].face, self.spare()[1])
            sx = self.size * (1 + self.delta.get(g, 0)) * k * .5 / self.REF
            sy = self.size * self.vs * k * .5 / self.REF
            face.set_transform(freetype.Matrix(int(sx * 65536), 0, 0, int(sy * 65536)),
                                    freetype.Vector(frac * 8, yq))
            face.load_glyph(abs(g), freetype.FT_LOAD_RENDER | freetype.FT_LOAD_NO_HINTING | freetype.FT_LOAD_NO_BITMAP)
            s = face.glyph
            b = s.bitmap
            if b.rows and b.width:
                raw = np.ctypeslib.as_array(b._FT_Bitmap.buffer, shape=(b.rows * abs(b.pitch),))
                a = raw.reshape(b.rows, abs(b.pitch))[:, :b.width].astype(np.float32) / 255
            else:
                a = None
            self._bitmaps[key] = (a, s.bitmap_left, s.bitmap_top)
        return self._bitmaps[key]

    def draw(self, text, up=UP + 6, down=DOWN + 4):
        """Half-resolution picture; baseline at row `up`, first letter starts at column PAD."""
        out = np.zeros((up + down, int(np.ceil(self.width(text) * .5)) + 2 * PAD), np.float32)
        x = float(PAD)
        for g, adv, xo, yo in self.shape(text):
            k = 1 + self.delta.get(g, 0)
            px = x + xo * self.size * k * .5
            whole = int(np.floor(px))
            frac = int((px - whole) * 8)
            a, left, top = self._bitmap(g, frac, int(yo * self.size * self.vs * .5 * 64))
            if a is not None:
                r0, c0 = up - top, whole + left
                r1, c1 = max(r0, 0), max(c0, 0)
                r2, c2 = min(r0 + a.shape[0], out.shape[0]), min(c0 + a.shape[1], out.shape[1])
                if r2 > r1 and c2 > c1:
                    b = a[r1 - r0:r2 - r0, c1 - c0:c2 - c0]
                    o = out[r1:r2, c1:c2]
                    o += b * (1 - o)
            x += adv * self.size * k * .5
        return out

    def letter_height(self):
        """Height of alef (or H) in page pixels."""
        for ch in "\u0627H":
            if self.covers(ch):
                a, _, top = self._bitmap(self.shape(ch)[0][0], 0, 0)
                return 2.0 * top
        return self.size * .6

    def to_json(self, folder):
        path = self.path.resolve()          # a font from elsewhere is only found again by its full path
        near = path.parent in (Path(folder).resolve(), ASSETS / "fonts")
        return dict(file=path.name if near else str(path), size=round(self.size, 3), vs=round(self.vs, 3),
                    delta={str(k): round(v, 4) for k, v in self.delta.items() if v})


def find_font(name, folder=None):
    for p in (Path(name), Path(folder or ".") / name, ASSETS / "fonts" / name):
        if p.is_file():
            return p
    sys.exit(tr(f"Font not found: {name}", f"لم يُعثر على الخط: {name}"))


class Drawer:
    """Averages several stand-in fonts, so no single font's quirks dominate."""

    def __init__(self, fonts, mirror=False):
        self.fonts, self.mirror = fonts, mirror

    def width(self, text):
        """Mean width at half resolution."""
        return float(np.mean([f.width(text) for f in self.fonts])) * .5

    def able(self, word):
        """The fonts that have every character of a word."""
        return [f for f in self.fonts if f.covers(word)]

    def templates(self, text):
        fonts = self.able(text) or self.fonts
        widths = [f.width(text) * .5 for f in fonts]
        mean = float(np.mean(widths))
        pics = [f.draw(text) for f in fonts]
        out = []
        for stretch, _ in STRETCH:
            w = mean * stretch
            cols = int(np.ceil(w)) + 2 * PAD
            acc = np.zeros((pics[0].shape[0], cols), np.float32)
            for pic, w0 in zip(pics, widths):
                k = w / max(w0, 1e-3)
                acc += cv2.warpAffine(pic, np.float32([[k, 0, PAD - PAD * k], [0, 1, 0]]), (cols, pic.shape[0]))
            t = cv2.GaussianBlur(acc / len(pics), (0, 0), BLUR)[6:6 + ROWS]
            t -= t.mean(1, keepdims=True)      # ignore overall line darkness, keep the shapes
            out.append((int(round(w)), t[:, ::-1] if self.mirror else t))
        return out


# ------------------------------------------------------------------ the page
def cores(mask, core):
    """Keep only the blobs of a mask that contain a core."""
    _, blob = cv2.connectedComponents(mask.astype(np.uint8))
    good = np.zeros(blob.max() + 1, np.uint8)
    good[blob[core & mask]] = 1
    good[0] = 0
    return good[blob]


def front_ink(img, level=.42, chroma=26., core=0.):
    """Mask of everything printed or written on the front sheet, slightly grown."""
    lab = cv2.cvtColor(img.astype(np.uint8), cv2.COLOR_BGR2LAB).astype(np.float32)
    y = cv2.cvtColor(img.astype(np.uint8), cv2.COLOR_BGR2GRAY).astype(np.float32)
    small = cv2.resize(y, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31))
    paper = cv2.GaussianBlur(cv2.morphologyEx(small, cv2.MORPH_CLOSE, k), (0, 0), 12)
    paper = cv2.resize(paper, (y.shape[1], y.shape[0]), interpolation=cv2.INTER_LINEAR)
    dark = paper - y
    depth = np.percentile(dark, 99.5)
    ink = dark > level * depth
    if core:            # keep only blobs that reach full depth: print does, a trace lit from behind does not
        ink = cores(ink, dark > core * depth) > 0
    ab = lab[..., 1:]
    mid = np.stack([cv2.resize(cv2.GaussianBlur(cv2.medianBlur(
        cv2.resize(ab[..., i], None, fx=.125, fy=.125, interpolation=cv2.INTER_AREA), 5), (0, 0), 14),
        (y.shape[1], y.shape[0])) for i in range(2)], -1)
    ink |= (np.sqrt(((ab - mid) ** 2).sum(-1)) > chroma) & (dark > .12 * depth)
    n = int(round(.39 * LETTER)) | 1
    return cv2.dilate(ink.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (n, n)))


def masked_blur(a, w, s):
    return cv2.GaussianBlur(a * w, (0, 0), s) / (cv2.GaussianBlur(w, (0, 0), s) + 1e-3)


def half(a):
    return cv2.resize(a.astype(np.float32), None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)


def with_marks(text, w, s):
    """Width and scores of a word once its brackets and full stop have their room."""
    lead = 6 if text[0] in "(\u00ab" else 0
    tail = 6 if text.rstrip(".,\u060c:")[-1:] in (")", "\u00bb") else 3 if text[-1] in ".\u060c," else 0
    if tail:
        s = np.concatenate([s[tail:], np.full(tail, -1e3, np.float32)])
    return w + lead + tail, s


class Page:
    def __init__(self, folder, fonts=True, mirror=None):
        self.dir = Path(folder)
        self.case = load_case(folder)
        self.img = read_image(self.dir / self.case.get("page", "page.png")).astype(np.float32)
        self.ltr = self.case.get("direction", "rtl") == "ltr"
        self.on_back = self.case.get("mirrored", False) if mirror is None else mirror
        self._prepare()
        self.lines = {k: float(v) for k, v in self.case.get("lines", {}).items()}
        cal = self.case.get("trace", {})
        self.c, self.s2 = float(cal.get("strength", 5.)), float(cal.get("noise", 16.))
        self.cache = {}
        self.drawer = None
        if fonts and self.case.get("fonts"):
            self.drawer = Drawer([Font(find_font(f["file"], self.dir), f["size"], f["vs"], f["delta"])
                                  for f in self.case["fonts"]], mirror=self.ltr)

    def setup(self):
        """Marks everything a verdict depends on besides the wording, so an outdated one can be told apart."""
        keys = "lines", "fonts", "trace", "mirrored", "direction", "ink_level"
        return zlib.crc32(json.dumps([self.case.get(k) for k in keys]).encode())

    def _prepare(self):
        img, level = self.img, self.case.get("ink_level", .42)
        ink = front_ink(img, level)
        self.lit = self._is_lit(ink)
        if self.lit:
            ink = front_ink(img, level, core=.72)
        w = (1 - ink).astype(np.float32)
        s = 1.4 * LETTER
        bg = np.dstack([masked_blur(img[..., i], w, s) for i in range(3)])
        trace = (bg - img) @ CHANNELS                 # positive where the paper is darker
        # for font fitting: the front print alone
        self.darkness = half(np.clip(trace, 0, None)) * (half(ink) > .3)
        t = trace.copy()
        t[ink > 0] = 0
        g, vis = half(t), (half(ink) < .01).astype(np.float32)
        g = (g - masked_blur(g, vis, .49 * LETTER)) * vis
        g = cv2.GaussianBlur(g, (0, 0), .8) * vis
        if not self.lit:        # specks of front ink are far darker than a faint trace: they count as strong noise at most
            most = 3 * 1.4826 * float(np.median(np.abs(g[vis > 0]))) if vis.any() else 0
            g = np.clip(g, -most, most)
        self.ink, self.view = ink, (img - bg) @ CHANNELS
        # Matching always walks right to left. Left-to-right scripts are handled by mirroring
        # both page and wording; text printed on the back of the sheet by mirroring the page.
        flip = self.ltr != self.on_back
        self.flipped = flip
        self.g = np.ascontiguousarray(g[:, ::-1] if flip else g).astype(np.float32)
        self.vis = np.ascontiguousarray(vis[:, ::-1] if flip else vis).astype(np.float32)
        self.h, self.w = self.g.shape
        self.n = sfft.next_fast_len(self.w, real=True)

    def _is_lit(self, ink):
        """A page lit from behind shows a trace that is deep next to the front print."""
        small = lambda a: cv2.resize(a.astype(np.float32), None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
        y, ink = small(cv2.cvtColor(self.img.astype(np.uint8), cv2.COLOR_BGR2GRAY)), small(ink)
        free = (ink < .01).astype(np.float32)
        dark = masked_blur(y, free, .35 * LETTER) - y
        return bool((ink > .9).any() and np.percentile(dark[free > 0], 99) > .12 * np.percentile(dark[ink > .3], 90))

    # positions: page pixels <-> internal half-resolution columns
    def col(self, x):
        return int(round((self.w * 2 - x if self.flipped else x) / 2))

    def px(self, col):
        return int(round(self.w * 2 - col * 2 if self.flipped else col * 2))

    def strip(self, base):
        """The trace and the visible area around one line."""
        y0 = int(round(base / 2)) - UP
        a, b = np.zeros((ROWS, self.w), np.float32), np.zeros((ROWS, self.w), np.float32)
        s, e = max(y0, 0), min(y0 + ROWS, self.h)
        if e > s:
            a[s - y0:e - y0], b[s - y0:e - y0] = self.g[s:e], self.vis[s:e]
        return a, b

    def window(self, base):
        return tuple(sfft.rfft(x, self.n) for x in self.strip(base))

    def points_at(self, templates, strip, cols):
        """Points of templates of one size at a few columns: far quicker than the whole line."""
        n = templates[0].shape[1]
        t = np.stack(templates).reshape(len(templates), -1)
        g, v = (np.stack([x[:, c:c + n].ravel() for c in cols], 1) for x in strip)
        return self.points(t @ g, t * t @ v)

    def correlate(self, templates, windows):
        """Match value and visible energy of each template at every column, for each window."""
        cols = max(t.shape[1] for t in templates)
        t = np.zeros((len(templates), ROWS, cols), np.float32)
        for i, x in enumerate(templates):
            t[i, :, :x.shape[1]] = x
        ft, ft2 = np.conj(sfft.rfft(t, self.n)), np.conj(sfft.rfft(t * t, self.n))
        out = []
        for fg, fv in windows:
            out.append((sfft.irfft((ft * fg).sum(1), self.n).astype(np.float32),
                        np.maximum(sfft.irfft((ft2 * fv).sum(1), self.n), 0).astype(np.float32)))
        return out

    def points(self, cov, vt):
        """Evidence for the wording over blank paper, given the trace strength and noise."""
        return (self.c * cov - .5 * self.c ** 2 * vt) / self.s2

    def word(self, text, line):
        """Scores of a word at every column of a line: [(width, scores)] for each stretch."""
        if (text, line) not in self.cache:
            if not hasattr(self, "_win"):
                self._win = {k: self.window(b) for k, b in self.lines.items()}
            tm = self.drawer.templates(core(text))
            res = self.correlate([t for _, t in tm], list(self._win.values()))
            for (cov, vt), name in zip(res, self._win):
                out = []
                for i, (w, t) in enumerate(tm):
                    m = self.w - t.shape[1] + 1
                    s = self.points(cov[i, :m], vt[i, :m]) if m > 0 else np.zeros(0, np.float32)
                    out.append(with_marks(text, w, s))
                self.cache[(text, name)] = out
        return self.cache[(text, line)]

    def fit(self, text, line, right=None, left=None, gaps=range(3, 13), tol=2, even=.3):
        """Best placement of a phrase on a line, keeping word spacing nearly even.

        right/left: (min, max) page pixels for the reading start and end, or None for anywhere.
        Returns (points, gap, [(word, x_right, x_left, points)]) or None."""
        words = text.split()
        data = [self.word(w, line) for w in words]
        size, low = self.w + 40, -1e8
        gaps = np.array(list(gaps))
        g_ = np.arange(len(gaps))[:, None]
        def span(r):
            a, b = sorted((self.col(r[0]), self.col(r[1])))
            return max(a, 0), min(b, size - 1)
        r_ok = span(right) if right else (0, size - 1)
        l_ok = span(left) if left else (0, size - 1)
        if r_ok[0] > r_ok[1] or l_ok[0] > l_ok[1]:      # limits beside the page
            return None
        # One row per candidate spacing. e[g, r]: best total so far if the next word starts at column r.
        e = np.full((len(gaps), size), -1e9, np.float32)
        e[:, r_ok[0]:r_ok[1] + 1] = 0
        step = np.arange(size) + gaps[:, None]
        inside = step < size
        step = np.minimum(step, size - 1)
        back = []
        for i, variants in enumerate(data):
            le = np.full_like(e, -1e9)                 # best total if this word ends at a column
            start, pts = np.zeros(e.shape, np.int32), np.zeros_like(e)
            for (w, s), (_, penalty) in zip(variants, STRETCH):
                n = min(len(s), size - w - PAD)
                if n <= 0:
                    continue
                v = e[:, w + PAD:w + PAD + n] + s[:n] - penalty
                here = le[:, PAD:PAD + n]
                m = v > here
                here[m] = v[m]
                np.copyto(start[:, PAD:PAD + n], np.arange(w + PAD, w + PAD + n, dtype=np.int32), where=m)
                np.copyto(pts[:, PAD:PAD + n], s[:n], where=m)
            back.append((start, pts))
            if i == len(data) - 1:
                break
            best, src = le.copy(), np.broadcast_to(np.arange(size, dtype=np.int32), le.shape).copy()
            for d in range(1, tol + 1):                # let the spacing wobble a little, at a cost
                for sh in (d, -d):
                    v = np.full_like(le, -1e9)
                    if sh > 0:
                        v[:, :-sh] = le[:, sh:]
                    else:
                        v[:, -sh:] = le[:, :sh]
                    v -= even * d * d
                    m = v > best
                    best[m] = v[m]
                    np.copyto(src, np.arange(size, dtype=np.int32) + sh, where=m)
            e = np.where(inside, best[g_, step], -1e9).astype(np.float32)
            back.append(src[g_, step])
        tail = le[:, l_ok[0]:l_ok[1] + 1]
        if not tail.size or tail.max() < low:
            return None
        g, p = np.unravel_index(int(tail.argmax()), tail.shape)
        total, p, pos = float(tail[g, p]), int(p) + l_ok[0], []
        for i in range(len(words) - 1, -1, -1):
            start, pts = back[2 * i]
            r = int(start[g, p])
            pos.append((words[i], self.px(r), self.px(p), round(float(pts[g, p]), 1)))
            if i:
                p = int(back[2 * i - 1][g, r])
        return round(total, 1), int(gaps[g]) * 2, pos[::-1]

    def openings(self, text, line, right, tol=2, even=.3):
        """Points of every opening of a phrase in one pass: [(end column, points)], `fit` without the places."""
        size, gaps, out = self.w + 40, np.arange(3, 13), []
        e = np.full((len(gaps), size), -1e9, np.float32)
        a, b = sorted((self.col(right[0]), self.col(right[1])))
        e[:, max(a, 0):max(min(b, size - 1), 0) + 1] = 0
        for word in text.split():
            le = np.full_like(e, -1e9)
            for (w, s), (_, penalty) in zip(self.word(word, line), STRETCH):
                n = min(len(s), size - w - PAD)
                if n > 0:
                    here = le[:, PAD:PAD + n]
                    np.maximum(here, e[:, w + PAD:w + PAD + n] + s[:n] - penalty, out=here)
            g, c = np.unravel_index(int(le.argmax()), le.shape)
            if le[g, c] < -1e8:
                break
            out.append((int(c), float(le[g, c])))
            best = le.copy()
            for d in range(1, tol + 1):
                np.maximum(best[:, :-d], le[:, d:] - even * d * d, out=best[:, :-d])
                np.maximum(best[:, d:], le[:, :-d] - even * d * d, out=best[:, d:])
            e = np.full_like(e, -1e9)
            for i, gap in enumerate(gaps):
                e[i, :size - gap] = best[i, gap:]
        return out


# ------------------------------------------------------------------ word statistics
class Language:
    """Word list plus two- and three-word statistics, used only to rank readings that fit."""

    def __init__(self, path=None, bias=None):
        z = np.load(path or ASSETS / "words_ar.npz")
        self.words = ["<s>"] + z["words"].tobytes().decode("utf-8").split("\n")
        self.size = len(self.words)
        self.uni = np.r_[0, z["uni"].astype(np.float64)]
        self.bk, self.bc = np.cumsum(z["bi_step"].astype(np.int64)), z["bi_count"].astype(np.float32)
        self.tk, self.tc = np.cumsum(z["tri_step"].astype(np.int64)), z["tri_count"].astype(np.float32)
        self.B = int(z["base"])
        extra, seqs = [], []
        self.index = {w: i for i, w in enumerate(self.words)}
        for s in bias or []:
            seq = re.findall(r"\w+", MARKS.sub("", s))
            for w in seq:
                if w not in self.index:
                    self.index[w] = len(self.words)
                    self.words.append(w)
                    extra.append(w)
            if seq:
                seqs.append([self.index[w] for w in seq])
        self.p1 = np.full(len(self.words), 3e-8)
        self.p1[1:self.size] = self.uni[1:self.size] / self.uni.sum()
        self.b1, self.b2, self.b3 = np.zeros(len(self.words)), {}, {}
        for q in seqs:
            a = b = 0
            for i in q:
                self.b1[i] += 1
                self.b2.setdefault(b, {}).setdefault(i, 0)
                self.b2[b][i] += 1
                self.b3.setdefault((a, b), {}).setdefault(i, 0)
                self.b3[(a, b)][i] += 1
                a, b = b, i
        self.mix = .4 if seqs else 0.
        if seqs:
            self.b1 /= self.b1.sum()
        self._t = np.zeros(len(self.words))
        self.after2 = functools.lru_cache(maxsize=20000)(self._after2)
        self.after3 = functools.lru_cache(maxsize=20000)(self._after3)

    def _slice(self, keys, counts, start):
        i, j = np.searchsorted(keys, [start, start + self.B])
        return (keys[i:j] - start, counts[i:j], float(counts[i:j].sum())) if j > i else None

    def _after2(self, b):
        return self._slice(self.bk, self.bc, b * self.B) if b < self.size else None

    def _after3(self, a, b):
        return self._slice(self.tk, self.tc, (a * self.B + b) * self.B) if a < self.size and b < self.size else None

    def _blend(self, p, found, ids, k):
        if found:
            self._t[found[0]] = found[1]
            n = len(found[0]) * k + 1
            p = (self._t[ids] + n * p) / (found[2] + n)
            self._t[found[0]] = 0
        return p

    def logp(self, a, b, ids):
        """log probability of each word in ids after the words a, b (0 = start of sentence)"""
        p = self._blend(self._blend(self.p1[ids], self.after2(b), ids, 1.), self.after3(a, b), ids, 1.)
        if self.mix:
            def own(d):
                return (np.array(list(d)), np.array(list(d.values()), float), float(sum(d.values()))) if d else None
            q = .9 * self.b1[ids] + .1 * self.p1[ids]
            q = self._blend(self._blend(q, own(self.b2.get(b)), ids, .7), own(self.b3.get((a, b))), ids, .5)
            p = (1 - self.mix) * p + self.mix * q
        return np.log(p + 1e-12)

    def ids(self, text):
        return [self.index.get(w, len(self.words) - 1) for w in MARKS.sub("", text).split()]


def language_for(case, bias=None):
    """The word list named in case.json, or the bundled Arabic one if the front text is Arabic.
    That one is news and law, so it learns the tone of contracts and letters from bundled sentences,
    and counts the user's own (`bias`) four times."""
    path = case.get("language")
    front = "".join(t for _, t in case.get("front_text", []))
    if path == "none" or (not path and front and not re.search("[\u0621-\u064a]", front)):
        return None
    if path and not Path(path).is_file():
        path = ASSETS / path
    p, own = Path(path or ASSETS / "words_ar.npz"), (bias or []) * 4
    if not path:
        own += (ASSETS / "phrases_ar.txt").read_text("utf-8").splitlines()
    return Language(p, own) if p.is_file() else None


# ------------------------------------------------------------------ command: clean
def front_bands(page):
    """Rows of printed text on the front sheet: [(top, bottom, baseline, left, right)] in page pixels."""
    d = page.darkness
    d = np.where(d > .25 * np.percentile(d, 99.5), d, 0)
    row = cv2.GaussianBlur(d.sum(1, keepdims=True), (1, 0), sigmaX=1, sigmaY=1.5)[:, 0]
    on = row > .06 * np.percentile(row, 98)
    out, y = [], 0
    while y < len(on):
        if on[y]:
            e = y
            while e < len(on) and on[e]:
                e += 1
            if e - y >= 8:
                cols = np.where(d[y:e].sum(0) > 0)[0]
                out.append((y * 2, e * 2, (y + int(row[y:e].argmax())) * 2, int(cols[0] * 2), int(cols[-1] * 2)))
            y = e
        y += 1
    return out


def enhanced(page, gain=9.):
    v = page.view.copy()
    v[page.ink > 0] = 0
    v = cv2.GaussianBlur(v, (0, 0), 2.)
    v -= cv2.GaussianBlur(v, (0, 0), 40)
    g = cv2.cvtColor(np.clip(215 + gain * v, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    g[page.ink > 0] = (250, 232, 205)
    return g


def label(img, text, x, y, colour=(0, 0, 210)):
    cv2.putText(img, text, (int(x), int(y)), cv2.FONT_HERSHEY_SIMPLEX, .8, (255, 255, 255), 5, cv2.LINE_AA)
    cv2.putText(img, text, (int(x), int(y)), cv2.FONT_HERSHEY_SIMPLEX, .8, colour, 2, cv2.LINE_AA)


def caption(img, text, y, size=30, colour=(70, 70, 70)):
    """One line of text at the reading edge. Arabic goes word by word, so numbers stay the right way round."""
    if UI == "en":
        cv2.putText(img, text, (10, y), cv2.FONT_HERSHEY_SIMPLEX, .7, colour, 2, cv2.LINE_AA)
        return
    fonts = [Font(find_font(n), size * 2) for n in ("vazirmatn-arabic-400-normal.ttf", "LiberationSans-Regular.ttf")]
    x = img.shape[1] - 16.
    for w in text.replace("\u060c", " \u060c").split():
        if w == "\u060c":                       # a comma sits right against the word before it
            x += .28 * size
        f = next((f for f in fonts if f.covers(w)), fonts[-1])
        pic = f.draw(w, up=size + 4, down=size // 2 + 4)
        x -= .5 * f.width(w)
        m = np.float32([[1, 0, x - PAD], [0, 1, y - size - 4]])
        a = np.clip(cv2.warpAffine(pic, m, (img.shape[1], img.shape[0])), 0, 1)[..., None]
        img[:] = (img * (1 - a) + np.array(colour, np.float32) * a).astype(np.uint8)
        x -= .28 * size


def rotate(img, deg):
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), deg, 1)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def best_rotation(img, most=5.):
    s = 700 / img.shape[1]
    ink = (front_ink(cv2.resize(img, None, fx=1500 / img.shape[1], fy=1500 / img.shape[1])) > 0).astype(np.float32)
    ink = cv2.resize(ink, (700, int(img.shape[0] * s)), interpolation=cv2.INTER_AREA)
    def sharp(a):
        r = rotate(ink, a).sum(1)
        return float((np.diff(r) ** 2).sum())
    a = max(np.arange(-most, most + .01, .25), key=sharp)
    return float(max(np.arange(a - .25, a + .26, .05), key=sharp))


def cmd_clean(a):
    img = read_image(a.image)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.corners:
        p = np.float32([[float(v) for v in c.split(",")] for c in a.corners])
        if not a.room:
            p += .01 * (p.mean(0) - p)  # just inside the paper, so no strip of the desk gets in
        d = lambda i, j: float(np.linalg.norm(p[i] - p[j]))
        w, h = max(d(0, 1), d(3, 2)), max(d(0, 3), d(1, 2))
        room = a.room / 100
        x, y = a.width * room / (1 + 2 * room), a.width * h / w * room / (1 + 2 * room)
        W, H = a.width, int(a.width * h / w)
        m = cv2.getPerspectiveTransform(p, np.float32([[x, y], [W - x, y], [W - x, H - y], [x, H - y]]))
        img = cv2.warpPerspective(img, m, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    k = a.width / img.shape[1]
    if abs(k - 1) > .01:
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
    # corners already level the page; what is left to turn is small
    deg = best_rotation(img, 1. if a.corners else 5.) if a.rotate == "auto" else float(a.rotate)
    if abs(deg) > .02:
        img = rotate(img, deg)
    write_image(out / "page.png", img)
    save_case(out, dict(page="page.png", source=Path(a.image).name, direction=a.direction))
    page = Page(out, fonts=False)
    if a.rotate == "auto":              # a bent sheet: level its own printed lines too
        shape, gain, rows = line_shape(page.darkness, np.ones_like(page.darkness))
        if gain > 1.05 and rows > 3:
            img = level(img, shape)
            write_image(out / "page.png", img)
            page.case["front_shape"] = shape
            save_case(out, page.case)
            page = Page(out, fonts=False)
    write_image(out / "enhanced.png", enhanced(page))
    pic = img.copy()
    bands = front_bands(page)
    for i, (t, b, base, l, r) in enumerate(bands, 1):
        cv2.rectangle(pic, (l, t), (r, b), (0, 150, 0), 1)
        label(pic, f"F{i}", max(2, l - 48), base)
    write_image(out / "front_lines.png", pic)
    page.case["front_bands"] = {f"F{i}": b[2] for i, b in enumerate(bands, 1)}
    save_case(out, page.case)
    print(tr(f"Straightened by {deg:+.2f} degrees. Found {len(bands)} printed lines on the front (F1-F{len(bands)}).", f"عُدّل ميلان الصفحة بمقدار {abs(deg):.2f} درجة. عدد الأسطر المطبوعة في الوجه الأمامي: {len(bands)}"))
    print(tr(f"Look at {out/'enhanced.png'} (front print masked, faint trace boosted).", f"افتح الصورة المحسّنة: {out/'enhanced.png'}"))
    print(tr(f"Next: type the front text into a file, one line each, as 'F3: words...', using {out/'front_lines.png'}.", f"الخطوة التالية: اكتب نص الوجه الأمامي في ملف، مستعيناً بأرقام الأسطر في: {out/'front_lines.png'}"))


# ------------------------------------------------------------------ command: look
def eye_view(page, soft=1.):
    """The page as the eye wants it: trace in black, front print only tinted, in its true shape."""
    v = page.view
    depth = np.percentile(-v[page.ink == 0], 99)
    front = np.percentile(-v[page.ink > 0], 90) if page.ink.any() else 100.
    # A page lit from behind shows a deep trace: only what is clearly darker than it is front print.
    lit = depth > .12 * front
    dark = cv2.GaussianBlur(-v, (0, 0), 1)
    if lit:
        ink = cores(dark > max(1.35 * depth, .42 * front), dark > .75 * front)
    else:
        ink = cv2.dilate((dark > .3 * front).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    free = (ink == 0).astype(np.float32)
    v = masked_blur(v, free, soft)
    v = v - masked_blur(v, free, 40)
    spread = np.sqrt(masked_blur(v * v, free, 90))     # even out parts where the sheets lie further apart
    v /= np.maximum(spread, .9 * np.median(spread))
    g = cv2.cvtColor(np.clip(238 + 75 * v, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    m = cv2.GaussianBlur(ink.astype(np.float32), (0, 0), .7)[..., None]
    return (g * (1 - m) + np.float32((255, 200, 120)) * m).astype(np.uint8)


def plain_view(page):
    """The page without a mask or colours: trace in mid grey, front print in black."""
    dark = cv2.GaussianBlur(-page.view, (0, 0), .8)
    low, deep = np.percentile(dark[page.ink == 0], [30, 99.5])
    v = np.clip(1 - .55 * (dark - low) / max(deep - low, 1), 0, 1)
    return cv2.cvtColor((255 * v).astype(np.uint8), cv2.COLOR_GRAY2BGR)


def cmd_look(a):
    page = Page(a.work, fonts=False)
    back = page.on_back if a.side == "auto" else a.side == "back"
    pic = plain_view(page) if a.plain else eye_view(page, max(a.soft, .3))
    left, right = a.cols or (0, pic.shape[1])
    pic = pic[:, left:right]
    top, end = a.rows or (0, pic.shape[0])
    zoom = a.zoom * 1500 / page.img.shape[1]
    step = max(100, int(1100 / zoom))
    for old in page.dir.glob("look_*.png"):
        old.unlink()
    y, n = top, 0
    while y < end:
        cut = pic[y:min(y + step, end)]
        cut = cv2.resize(cut[:, ::-1] if back else cut, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
        for r in range(-(-y // 100) * 100, min(y + step, end), 100):
            label(cut, str(r), 2, (r - y) * zoom + 8, (0, 120, 0))
        for x in range(-(-left // 100) * 100, left + pic.shape[1], 100):
            label(cut, str(x), (left + pic.shape[1] - x if back else x - left) * zoom, 14, (160, 0, 160))
        n += 1
        write_image(page.dir / f"look_{n}.png", cut)
        if y + step >= end:
            break
        y += step - 90                                  # a line cut by one picture is whole in the next
    print(tr(f"Wrote {page.dir/'look_1.png'} to look_{n}.png: hidden text in black, front print in light blue, green numbers are y positions, purple ones x positions.", f"حُفظت {n} صور: look_1.png وما بعدها. النص المخفي بالأسود، ونص الوجه الأمامي بالأزرق الفاتح، والأرقام الخضراء مواضع رأسية، والبنفسجية مواضع أفقية"))
    print(tr("If the black letters are mirrored, run it again with --side " + ("separate" if back else "back"), "إن ظهرت الحروف السوداء معكوسة فأعد التشغيل مع --side " + ("separate" if back else "back")))


# ------------------------------------------------------------------ command: fontfit
def split_words(page, text, base, level=.3):
    """Pair each printed word on a front line with its left and right edge."""
    b = int(base / 2)
    d = page.darkness[max(0, b - 20):b + 14]
    m = (d > level * np.percentile(page.darkness, 99.5)).sum(0) > 0
    xs = np.where(m)[0]
    if not len(xs):
        return []
    cuts = np.where(np.diff(xs) > 1)[0]
    runs = [(int(q[0]), int(q[-1])) for q in np.split(xs, cuts + 1)]
    words = text.split()
    if len(runs) < len(words):
        return []
    order = sorted(range(len(runs) - 1), key=lambda i: runs[i][1] - runs[i + 1][0])
    cut = sorted(order[:len(words) - 1])
    groups, s = [], 0
    for i in cut + [len(runs) - 1]:
        groups.append((runs[s][0], runs[i][1]))
        s = i + 1
    if not page.ltr:
        groups = groups[::-1]
    return list(zip(words, groups))


def split_rows(page, rows, fonts):
    """Words of all front lines with their edges: [(word, edges, baseline)]. A strong trace glues printed words
    together, so each line is cut at the darkness where word widths agree best with the fonts."""
    good, rest = [], []
    for b, t in rows:
        best = (-1., [])
        for level in (.3, .45, .6):
            cut = [(w, e, b) for w, e in split_words(page, t, b, level) if e[1] - e[0] > 6 and all(f.covers(w) for f in fonts)]
            if len(cut) < 4:            # too few to judge
                rest += cut if level == .3 else []
                continue
            drawn = np.mean([[sum(g[1] for g in f.shape(w)) for w, _, _ in cut] for f in fonts], axis=0)
            best = max(best, (float(np.corrcoef(drawn, [r - l for _, (l, r), _ in cut])[0, 1]), cut), key=lambda q: q[0])
            if best[0] > .9:            # the usual cut is good enough
                break
        good += best[1] if best[0] > .9 else []
        rest += best[1] if best[0] <= .9 else []
    return good if len(good) >= 12 else good + rest


def fit_widths(font, data, lam=150.):
    """Set the font size and nudge single letter widths so drawn words match printed widths."""
    ids = sorted({g for w, _ in data for g, *_ in font.shape(w)})
    ix = {g: i for i, g in enumerate(ids)}
    x, y = np.zeros((len(data), len(ids))), np.array([2. * (r - l + 1) for _, (l, r) in data])
    for i, (w, _) in enumerate(data):
        for g, adv, _, _ in font.shape(w):
            x[i, ix[g]] += adv
    p = np.c_[x.sum(1), np.ones(len(y))]
    co = np.linalg.lstsq(p, y, rcond=None)[0]
    keep = np.abs(y - p @ co) < 3 * np.std(y - p @ co) + 1e-6      # drop badly split words
    co = np.linalg.lstsq(p[keep], y[keep], rcond=None)[0]
    z, r = x[keep] * co[0], y[keep] - p[keep] @ co
    d = np.linalg.solve(z.T @ z / 9 + lam * np.eye(len(ids)), z.T @ r / 9)
    # misread front lines can give a size of zero or less, which can't be drawn
    font.size, font.delta = max(float(co[0]), 1.), {g: float(np.clip(d[i], -.4, .5)) for g, i in ix.items()}
    font.changed()


def crop(page, base, l, r):
    d = cv2.copyMakeBorder(page.darkness, 40, 40, 0, 0, cv2.BORDER_CONSTANT)      # the line may touch the edge
    b = int(base / 2) + 40
    return cv2.GaussianBlur(d, (0, 0), 1.2)[b - UP - 6:b + DOWN + 10, max(0, l - 10):r + 12].astype(np.float32)


def likeness(font, word, target):
    t = cv2.GaussianBlur(font.draw(word), (0, 0), BLUR)[8:UP + DOWN + 6]
    t = t - t.mean(1, keepdims=True)
    q = target - target.mean(1, keepdims=True)
    if q.shape[1] < t.shape[1]:
        q = cv2.copyMakeBorder(q, 0, 0, 0, t.shape[1] - q.shape[1], cv2.BORDER_CONSTANT)
    if q.shape[0] < t.shape[0]:
        return 0.
    return float(cv2.matchTemplate(q, t, cv2.TM_CCORR_NORMED).max())


def tune(font, data, targets, rounds=(.1, .05)):
    """Small coordinate search over letter widths and height, judged by shape."""
    uses = {}
    for i, (w, _) in enumerate(data):
        for g, *_ in font.shape(w):
            uses.setdefault(g, set()).add(i)
    score = [likeness(font, w, t) for (w, _), t in zip(data, targets)]
    first = dict(font.delta)
    for step in rounds:
        for vs in (font.vs - step / 2, font.vs + step / 2):
            old, font.vs = font.vs, vs
            font.changed()
            new = [likeness(font, w, t) for (w, _), t in zip(data, targets)]
            if np.mean(new) > np.mean(score):
                score = new
            else:
                font.vs = old
                font.changed()
        for g in sorted(uses, key=lambda g: -len(uses[g])):
            if len(uses[g]) < 2:
                continue
            base, here = font.delta.get(g, 0.), sorted(uses[g])
            best = (sum(score[i] for i in here) - (base - first.get(g, 0)) ** 2, base, None)
            for s in (-step, step):
                font.delta[g] = base + s
                font.changed()
                v = [likeness(font, data[i][0], targets[i]) for i in here]
                t = sum(v) - (font.delta[g] - first.get(g, 0)) ** 2
                if t > best[0] + 1e-4:
                    best = (t, base + s, v)
            font.delta[g] = best[1]
            font.changed()
            if best[2]:
                for i, v in zip(here, best[2]):
                    score[i] = v
    return float(np.mean(score))


def parse_front(path, bands):
    out = []
    for row in Path(path).read_text("utf-8-sig").splitlines():
        m = re.match(r"\s*(F\d+|\d+)\s*[:=]\s*(.+)", row)
        if m:
            key = m.group(1)
            if key.startswith("F") and key not in bands:
                sys.exit(tr(f"{key} isn't one of the detected front lines ({', '.join(bands)})", f"السطر {key} ليس من أسطر الوجه الأمامي المكتشفة ({', '.join(bands)})"))
            out.append((float(bands[key]) if key.startswith("F") else float(key), m.group(2).strip()))
    if not out:
        sys.exit(tr("No usable rows. Write each front line as 'F3: words...' or '606: words...' (its baseline)", "لا توجد أسطر صالحة. اكتب كل سطر بهذا الشكل: F3: الكلمات المطبوعة"))
    return out


def baseline_offsets(page, font, rows):
    """Vertical offset of each front word against the drawn word: [(row, x, y)]"""
    out = []
    for i, (base, text) in enumerate(rows):
        for w, (l, r) in split_words(page, text, base):
            if r - l < 14 or not font.covers(w):
                continue
            t = cv2.GaussianBlur(font.draw(w), (0, 0), BLUR)
            b = int(base / 2)
            y0 = b - UP - 6 - 10
            q = page.darkness[max(0, y0):b + DOWN + 14, max(0, l - 10):r + 12].astype(np.float32)
            if q.shape[0] < t.shape[0] or q.shape[1] < t.shape[1]:
                continue
            m = cv2.matchTemplate(q, t, cv2.TM_CCOEFF_NORMED)
            y, _ = np.unravel_index(m.argmax(), m.shape)
            if m.max() > .5:
                out.append((i, float(l + r), 2. * (max(0, y0) + y + UP + 6)))
    return out


def cmd_fontfit(a):
    case = load_case(a.work)
    case["page"] = "page.png"
    save_case(a.work, case)
    page = Page(a.work, fonts=False)
    rows = parse_front(a.text, case.get("front_bands", {}))
    names = a.fonts or [p.name for p in sorted((ASSETS / "fonts").glob("*.ttf"))]
    fonts = [Font(find_font(n, a.work)) for n in names]
    letters = {c for _, t in rows for c in t if c.isalpha()}
    fonts = [f for f in fonts if all(f.covers(c) for c in letters)]
    if not fonts:
        sys.exit(tr("None of the fonts has every letter used in the front text. Pass one with --fonts", "لا يحتوي أي خط من الخطوط المتاحة على كل حروف النص. حدّد خطاً آخر بالخيار --fonts"))

    # rough fit, then rescale the page so letters have the size the matcher expects
    data = split_rows(page, rows, fonts)
    if len(data) < 12:
        sys.exit(tr("Too few front words could be separated. Add more front lines, or check their F numbers", "عدد الكلمات التي أمكن فصلها قليل. أضف أسطراً أخرى أو راجع أرقامها"))
    ranked = []
    for f in fonts:
        fit_widths(f, [(w, e) for w, e, _ in data])
        ranked.append((np.mean([likeness(f, w, crop(page, b, *e)) for w, e, b in data]), f))
    ranked.sort(key=lambda t: -t[0])
    tall = ranked[0][1].letter_height()
    k = LETTER / max(tall, .1)
    total = k * case.get("enlarged", 1.)            # counted over repeated runs
    if total > MAX_ENLARGE:
        sys.exit(tr(f"The front letters measure only {tall:.0f} px, too small to be right. If the page was photographed at an angle, or with a lot around it, "
                    "run clean again with --corners. Otherwise check the F numbers and the words in the text file",
                    f"قيس ارتفاع حروف الوجه الأمامي بمقدار {tall:.0f} بكسل فقط، وهذا أصغر من المعقول. إذا صُوّرت الصفحة بزاوية أو ظهر حولها فراغ كبير "
                    "فأعد تنفيذ clean مع تحديد زوايا الصفحة بالخيار --corners، وإلا فراجع أرقام الأسطر F وكلماتها في ملف النص"))
    img = page.img
    if abs(k - 1) > .04:
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
        rows = [(b * k, t) for b, t in rows]
        case["front_bands"] = {n: v * k for n, v in case.get("front_bands", {}).items()}
        write_image(page.dir / "page.png", np.clip(img, 0, 255).astype(np.uint8))
        case["enlarged"] = round(total, 3)
        case.pop("lines", None)
        save_case(a.work, case)
        page = Page(a.work, fonts=False)
        print(tr(f"Resized the page by {k:.2f} so the letters have the size the matcher expects", f"غُيّر حجم الصفحة بنسبة {k:.2f} لتناسب الحروف المقاس المطلوب"))
        data = split_rows(page, rows, fonts)
        for _, f in ranked:
            fit_widths(f, [(w, e) for w, e, _ in data])

    # straighten what rotation alone left over: a slope that changes slowly down the page
    off = baseline_offsets(page, ranked[0][1], rows)
    if len(off) >= 15:
        n = len(rows)
        mid = page.w
        m = np.zeros((len(off), n + 2))
        y = np.array([o[2] for o in off])
        for j, (i, x, _) in enumerate(off):
            m[j, i] = 1
            m[j, n] = x - mid
            m[j, n + 1] = (x - mid) * (rows[i][0] - page.h) / 1000
        use = np.ones(len(off), bool)
        for _ in range(3):
            co = np.linalg.lstsq(m[use], y[use], rcond=None)[0]
            res = np.abs(y - m @ co)
            use = res < max(3., 2.5 * np.median(res))
        yy, xx = np.mgrid[0:page.img.shape[0], 0:page.img.shape[1]].astype(np.float32)
        slope = co[n] + co[n + 1] * (yy - page.h) / 1000
        if abs(slope).max() * page.w > 1.5 and not a.keep_shape:
            img = cv2.remap(page.img, xx, (yy + slope * (xx - mid)).astype(np.float32), cv2.INTER_CUBIC,
                            borderMode=cv2.BORDER_REPLICATE)
            write_image(page.dir / "page.png", np.clip(img, 0, 255).astype(np.uint8))
            page = Page(a.work, fonts=False)
            print(tr(f"Removed leftover tilt (up to {abs(slope).max() * page.w:.1f} px at the margins)", f"أُزيل ميلان متبقٍّ يصل إلى {abs(slope).max() * page.w:.1f} بكسل عند الهوامش"))
        rows = [(float(co[i]) if (np.array([o[0] for o in off]) == i).any() else rows[i][0], rows[i][1])
                for i in range(n)]
        data = split_rows(page, rows, fonts)

    # careful fit of the best few fonts
    done = []
    for _, f in ranked[:max(a.keep + 2, 4)]:
        fit_widths(f, [(w, e) for w, e, _ in data])
        targets = [crop(page, b, *e) for _, e, b in data]
        s = tune(f, [(w, e) for w, e, _ in data], targets)
        done.append((s, f))
        print(tr(f"  {f.path.name:<48} likeness to the front print {s:.3f}", f"التشابه {s:.3f}  {f.path.stem}"), flush=True)
    done.sort(key=lambda t: -t[0])
    if done[0][0] < .65:
        print(tr("Warning: the font doesn't match, so `test` can't be trusted yet. Check front.txt against front_lines.png, keep only lines whose words stand clearly apart, and start again from clean",
                 "تنبيه: الخط غير مطابق، ولا يمكن الاعتماد على test بعد. راجع نص الوجه الأمامي، وأبقِ الأسطر الواضحة فقط، ثم أعد العمل بدءاً من clean"))
    keep = [f for s, f in done[:a.keep] if s > done[0][0] - .08]
    case["fonts"] = [f.to_json(a.work) for f in keep]
    case["front_text"] = [[round(b, 1), t] for b, t in rows]
    save_case(a.work, case)
    write_image(page.dir / "enhanced.png", enhanced(page))
    print(tr(f"Using {len(keep)} stand-in fonts together. Above about 0.80 is good; below 0.65, try other fonts with --fonts", f"عدد الخطوط البديلة المستخدمة معاً: {len(keep)}. التشابه فوق 0.80 جيد، وإن كان دون 0.65 فجرّب خطوطاً أخرى"))


# ------------------------------------------------------------------ command: lines
def common_words(page, lang, n=70, lo=22, hi=75):
    pool = []
    if lang is not None:
        pool = [w for w in lang.words[1:700] if len(w) > 1]
    front = [w.strip("().,\u060c:;") for _, t in page.case.get("front_text", []) for w in t.split()]
    pool = list(dict.fromkeys(pool + [w for w in front if len(w) > 2]))
    pool = [w for w in pool if page.drawer.able(w) and lo <= page.drawer.width(w) <= hi]
    random.Random(1).shuffle(pool)
    return pool[:n]


def energy(page, words):
    """How strongly ordinary words match at each possible baseline (half-resolution rows)."""
    h, w = sfft.next_fast_len(page.h, real=True), page.n
    fg, fv = sfft.rfft2(page.g, (h, w)), sfft.rfft2(page.vis, (h, w))
    total = np.zeros(page.h - ROWS + 1)
    for t in words:
        _, tm = page.drawer.templates(t)[0]
        m = page.w - tm.shape[1] + 1
        cov = sfft.irfft2(fg * np.conj(sfft.rfft2(tm, (h, w))), (h, w))[:page.h - ROWS + 1, :m]
        vt = sfft.irfft2(fv * np.conj(sfft.rfft2(tm * tm, (h, w))), (h, w))[:page.h - ROWS + 1, :m]
        z = np.where(vt > .3 * (tm * tm).sum(), cov / np.sqrt(np.maximum(vt, 1e-6)), 0)
        total += np.sort(np.partition(z, -4, axis=1)[:, -4:], axis=1).mean(1)
    return total / len(words)          # index y0 means a baseline at row y0 + UP


def darkness(page, words):
    """How well the plain darkness of the rows fits drawn text at each possible baseline (same rows as `energy`)."""
    font = page.drawer.fonts[0]
    drawn = [cv2.GaussianBlur(font.draw(w), (0, 0), BLUR)[6:6 + ROWS].mean(1) for w in words if font.covers(w)]
    if not drawn:
        return np.zeros(page.h - ROWS + 1)
    p = np.mean(drawn, 0)
    total, seen = (np.lib.stride_tricks.sliding_window_view(x.sum(1), ROWS) for x in (page.g, page.vis))
    n = np.maximum(seen.sum(1, keepdims=True), 1)
    q = p - (seen * p).sum(1, keepdims=True) / n
    fit = ((total - seen * total.sum(1, keepdims=True) / n) * q).sum(1) / np.sqrt(np.maximum((seen * q * q).sum(1), 1e-6))
    return np.where(n[:, 0] > .15 * ROWS * page.w, fit, 0)


def peaks(e, min_gap):
    base = cv2.GaussianBlur(e.reshape(-1, 1).astype(np.float32), (1, 0), sigmaX=1, sigmaY=60)[:, 0]
    d = e - base
    order, got = np.argsort(-d), []
    for i in order:
        if d[i] <= 0:
            break
        if all(abs(i - j) >= min_gap for j in got):
            if d[i] >= d[max(0, i - 4):i + 5].max():
                got.append(int(i))
    return got, d


def hidden_shape(page):
    side = slice(None, None, -1 if page.flipped else 1)
    return line_shape(np.clip(page.g, 0, None)[:, side], page.vis[:, side])


def line_shape(g, vis):
    """How the lines run across a picture of ink: five numbers for `bend` (slope, bow, how both change
    down the page, skewed bow), how much sharper the lines get when levelled (1 = no better),
    and how far they stand out from the same page read at wrong slopes (below 3 = no even rows)."""
    k = 380 / g.shape[1]
    small = lambda a: cv2.resize(a, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    v = small(vis)
    g = small(g * vis) / np.maximum(v, 1e-3)
    y, x = np.nonzero(v > .5)
    some = np.random.default_rng(0).permutation(len(y))[:45000]     # plenty for a row profile, and quick
    y, x = y[some], x[some]
    if len(y) < 1000:
        return [0.] * 5, 1., 0.
    g, h = g[y, x], v.shape[0]
    g = np.minimum(g, np.percentile(g, 99))
    u, d = 2 * x / v.shape[1] - 1, 2 * y / h - 1
    blur = lambda r, s: cv2.GaussianBlur(r.astype(np.float32)[:, None], (1, 0), sigmaX=1, sigmaY=s)[:, 0]

    def sharp(q):
        at = np.clip(y - bend(q, u, d) * 190, 0, h - 1.01)
        i = at.astype(int)
        f = at - i
        n = np.bincount(i, 1 - f, h) + np.bincount(i + 1, f, h)
        r = np.bincount(i, g * (1 - f), h) + np.bincount(i + 1, g * f, h)
        full = n > .15 * n.max()
        r = np.where(full, r / np.maximum(n, 1), 0)
        r[~full] = np.median(r[full]) if full.any() else 0
        return float(((blur(r, .7) - blur(r, 7)) ** 2 * n).sum())
    q = max(([a, b, 0., 0., 0.] for a in np.arange(-.1, .101, .005) for b in np.arange(-.04, .041, .01)), key=sharp)
    best, step = sharp(q), .008
    while step > .0008:
        better = False
        for n in range(5):
            for t in (-step, step):
                new = [c + t * (m == n) for m, c in enumerate(q)]
                if abs(new[n]) < .12 and sharp(new) > best * 1.002:
                    q, best, better = new, sharp(new), True
        if not better:
            step /= 2
    wrong = np.median([sharp([a, 0., 0., 0., 0.]) for a in np.arange(-.2, .201, .01)])
    return [round(float(c), 4) for c in q], best / max(sharp([0.] * 5), 1e-9), best / max(wrong, 1e-9)


def slant(page):
    """One plain slope for the whole hidden sheet: the one with the sharpest rows, and how far it stands out."""
    vis = page.vis
    # ink left over from the front is far darker than the trace: let it count no more than strong noise
    g = np.clip(page.g, 0, 3 * 1.4826 * np.median(np.abs(page.g[vis > 0])))
    k = 700 / g.shape[1]
    small = lambda a: cv2.resize(a, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    v = small(vis)
    g = small(g * vis) / np.maximum(v, 1e-3)
    g = (g - np.average(g, weights=v)) * v
    h, w = v.shape
    blur = lambda r, s: cv2.GaussianBlur(r[:, None], (1, 0), sigmaX=1, sigmaY=s)[:, 0]

    def sharp(a):
        m = np.float32([[1, 0, 0], [-a, 1, a * w / 2]])
        total, seen = (cv2.warpAffine(x, m, (w, h)).sum(1) for x in (g, v))
        row = lambda s: blur(total, s) / np.maximum(blur(seen, s), .1 * w)
        return float(((row(1.2) - row(10)) ** 2 * seen).sum())
    tries = np.arange(-.15, .1501, .0025)
    got = [sharp(a) for a in tries]
    a = max(tries[int(np.argmax(got))] + np.arange(-.0025, .0026, .0005), key=sharp)
    return float(-a if page.flipped else a), max(got) / max(float(np.median(got)), 1e-9)


def turn(img, slope):
    """Turn the page about its middle so that lines with this slope lie level."""
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), math.degrees(math.atan(slope)), 1)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def bend(q, u, d):
    """Vertical shift of a hidden line, in half page widths, at u across and d down the page (-1 to 1)."""
    return (q[0] + q[2] * d) * u + (q[1] + q[3] * d) * u * u + q[4] * u ** 3


def level(img, q):
    h, w = img.shape[:2]
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    u, d = 2 * x / w - 1, 2 * y / h - 1
    return cv2.remap(img, x, (y + bend(q, u, d) * w / 2).astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def fill_gaps(rows):
    """Where evenly spaced lines have a hole of two or three steps, propose the missing ones."""
    steps = np.diff(rows)
    if len(steps) < 5:
        return []
    usual, out = float(np.median(steps)), []
    # when most short second lines are missed, the usual gap is really two steps
    half = [d for d in steps if .42 * usual <= d <= .58 * usual]
    for step in [usual] + ([float(np.median(half))] if len(half) > 1 else []):
        for i, d in zip(rows, steps):
            n = int(round(d / step))
            if 2 <= n <= 3 and abs(d - n * step) < .12 * n * step:
                new = [int(round(i + d * k / n)) for k in range(1, n)]
                out += [v for v in new if all(abs(v - o) > .3 * step for o in out)]
    return out


def cmd_lines(a):
    case = load_case(a.work)
    if not case.get("fonts"):
        sys.exit(tr("Run fontfit first", "نفّذ خطوة fontfit أولاً"))
    lang = language_for(case)
    case.update(page="page.png", hidden_shape=None, hidden_tilt=0.)
    save_case(a.work, case)
    page = Page(a.work, fonts=False)
    q, gain, rows = hidden_shape(page)
    grain = rows < 3 and gain < 1.5
    if grain:
        print(tr("Warning: the trace shows no evenly spaced rows. Most likely there is no hidden text here, or it is too faint to read. The lines marked in lines.png are probably paper grain",
                 "تنبيه: لا تظهر في الأثر صفوف منتظمة. الأرجح أنه لا يوجد نص مخفي، أو أنه أخفت من أن يُقرأ. الأسطر المعلّمة في lines.png قد تكون من حبيبات الورق"))
    if a.tilt is not None or not page.lit and not a.keep_shape:     # too faint to follow bends: a sheet behind lies at one plain angle
        gain = 1.
        slope, clear = slant(page) if a.tilt is None else (-math.tan(math.radians(a.tilt)), 99.)
        if clear > 2.4 and abs(slope) > .002:       # shuffled traces stay below 1.6, blank pages below 2.4
            case.update(page="page_level.png", hidden_tilt=round(math.degrees(math.atan(slope)), 2))
            write_image(page.dir / case["page"], np.clip(turn(page.img, slope), 0, 255).astype(np.uint8))
            save_case(a.work, case)
            print(tr(f"The hidden lines slope {-case['hidden_tilt']:+.1f} degrees against the front ones. Positions now refer to {page.dir / case['page']}",
                     f"الأسطر المخفية مائلة {abs(case['hidden_tilt']):.1f} درجة عن أسطر الوجه الأمامي. تُقاس المواضع الآن على الصورة: {page.dir / case['page']}"))
            if clear < 3.5:
                print(tr("That angle is not certain. If the rows in lines.png don't lie level, set it yourself with --tilt, or leave it out with --keep-shape",
                         "هذه الزاوية غير مؤكدة. إن لم تكن الصفوف أفقية في lines.png فحدّدها بنفسك بالخيار --tilt، أو ألغها بالخيار --keep-shape"))
    gain = 1. if a.keep_shape else gain
    if gain > 1.15:                 # the hidden sheet lies at its own angle, or bows: level its lines instead
        case.update(page="page_level.png", hidden_shape=q)
        write_image(page.dir / case["page"], np.clip(level(page.img, q), 0, 255).astype(np.uint8))
        save_case(a.work, case)
        slope, bow = -math.degrees(math.atan(q[0])), abs(q[1]) * page.w
        print(tr(f"The hidden lines slope {slope:+.1f} degrees against the front ones and bow {bow:.0f} px. Positions now refer to {page.dir / case['page']}",
                 f"الأسطر المخفية مائلة {abs(slope):.1f} درجة عن أسطر الوجه الأمامي ومقوّسة بمقدار {bow:.0f} بكسل. تُقاس المواضع الآن على الصورة: {page.dir / case['page']}"))
    both = {}
    for back in (False, True):
        page = Page(a.work, mirror=back)
        words = common_words(page, lang)
        if len(words) < 8:
            sys.exit(tr("Not enough ordinary words to search with. Add a word list (see build_words.py)", "عدد الكلمات الشائعة المتاحة للبحث غير كافٍ. أضف قائمة كلمات بواسطة build_words.py"))
        e = energy(page, words)
        got, d = peaks(e, min_gap=int(.62 * LETTER))
        both[back] = (got, d, float(np.mean(sorted((d[i] for i in got), reverse=True)[:8])))
    # without light behind the page its own back hardly shows, so that needs a clear lead
    way = both[True][2] > both[False][2] * (1 if page.lit else 1.1) if a.side == "auto" else a.side == "back"
    print(tr(f"Match strength: same way round {both[False][2]:.2f}, mirrored {both[True][2]:.2f}", f"قوة التطابق: في الاتجاه نفسه {both[False][2]:.2f}، ومعكوساً {both[True][2]:.2f}"))
    if both[way][2] < a.floor:
        print(tr("Warning: that is weak. There may be no hidden text, or it is too faint for this photo", "تنبيه: التطابق ضعيف. قد لا يوجد نص مخفي، أو أن أثره أخفت من أن يُقرأ في هذه الصورة"))
    ratio = both[way][2] / max(both[not way][2], 1e-6)
    where = (tr("on the BACK of this sheet (mirrored)", "على ظهر الورقة نفسها") if way else
             tr("on a SEPARATE sheet, the same way round", "على ورقة أخرى منفصلة"))
    if ratio < 1 / 1.08 and a.side != "auto":
        print(tr(f"The trace fits the other way round better. Going with your choice: {where}", f"الأثر أقرب إلى الاتجاه الآخر. الافتراض حسب اختيارك: {where}"))
    elif ratio > 1.08:
        sure = tr("clearly", "بوضوح") if ratio > 1.25 else tr("probably", "على الأرجح")
        print(tr(f"The hidden text is {sure} {where}", f"النص المخفي {where} ({sure})"))
    else:
        print(tr(f"Too close to call which way round it is. Going with: {where}", f"لا يمكن حسم موضع النص. الافتراض الحالي: {where}"))
    got, d, top = both[way]
    if not page.lit:            # a faint trace shows its rows better by their darkness than by the letters
        page = Page(a.work, mirror=way)
        words = common_words(page, lang)
        got, d = peaks(sum(x / max(float(np.std(peaks(x, page.h)[1])), 1e-9) for x in (energy(page, words), darkness(page, words))), min_gap=int(.62 * LETTER))
        top = float(np.mean(sorted((d[i] for i in got), reverse=True)[:8]))
    keep = sorted(i for i in got if d[i] > a.threshold * top)
    guessed = fill_gaps(keep)
    keep = sorted(keep + guessed)
    case["mirrored"] = bool(way)
    case["lines"] = {f"L{n}": (i + UP) * 2 for n, i in enumerate(keep, 1)}
    save_case(a.work, case)
    page = Page(a.work)
    pic = enhanced(page)
    for n, i in enumerate(keep, 1):
        y = (i + UP) * 2
        cv2.line(pic, (0, y), (pic.shape[1], y), (0, 140, 255), 1)
        label(pic, f"L{n}", 4, y - 4)
        how = tr("guessed from the spacing", "مقدَّر من تباعد الأسطر") if i in guessed else tr(f"strength {d[i] / top:4.2f}", f"القوة {d[i] / top:4.2f}")
        if not grain:
            print(tr(f"  L{n:<3} baseline y={y:<5} {how}", f"السطر L{n} عند الارتفاع {y}، {how}"))
    write_image(page.dir / "lines.png", pic)
    c, s2 = calibrate(page, lang, [(i + UP) * 2 for i in keep if i not in guessed])
    case["trace"] = dict(strength=round(c, 2), noise=round(s2, 2))
    case["margins"] = margins(page)
    save_case(a.work, case)
    print(tr(f"Trace strength {c:.1f} grey levels, noise {s2:.1f}. Text block x={case['margins'][0]} to {case['margins'][1]}", f"قوة الأثر {c:.1f}، والتشويش {s2:.1f}، وحدود النص الأفقية من {case['margins'][0]} إلى {case['margins'][1]}"))
    print(tr(f"Check {page.dir/'lines.png'}. Edit 'lines' in case.json to add, move or remove a line.", f"راجع مواضع الأسطر في: {page.dir/'lines.png'}"))


def calibrate(page, lang, seen, n=160):
    """Estimate how dark the hidden print is and how noisy the paper is."""
    words = common_words(page, lang, n=n, lo=26, hi=80)
    win = [page.window(b) for b in page.lines.values()]
    zs, best = [], []
    for w in words:
        _, t = page.drawer.templates(w)[0]
        for cov, vt in page.correlate([t], win):
            m = page.w - t.shape[1] + 1
            ok = vt[0, :m] > .35 * (t * t).sum()
            z = np.where(ok, cov[0, :m] / np.sqrt(np.maximum(vt[0, :m], 1e-6)), 0)
            zs.append(z[ok][::9])
            i = int(z.argmax())
            best.append((float(z[i]), float(cov[0, i] / max(vt[0, i], 1e-6))))
    z = np.concatenate(zs)
    # Half the measured variance: this keeps points on the scale the verdict limits were set with.
    s2 = .5 * float((np.median(np.abs(z - np.median(z))) * 1.4826) ** 2)
    best.sort(reverse=True)
    lucky = float(np.median([b for _, b in best[:max(12, len(best) // 40)]])) * .8
    # The luckiest matches overrate the strength. What the rows vary more than the paper between them,
    # against how much drawn text varies, gives it directly.
    def varies(top, end):
        rows = [slice(max(0, int(b / 2) + top), int(b / 2) + end) for b in seen]
        return sum(float((page.g[r] ** 2 * page.vis[r]).sum()) for r in rows) / max(sum(float(page.vis[r].sum()) for r in rows), 1)
    drawn = np.mean([(t[UP - 14:UP + 2] ** 2).sum() / (16 * (w + 4)) for x in words[:60] for w, t in [page.drawer.templates(x)[0]]])
    c = float(np.sqrt(max(varies(-14, 2) - varies(9, 14), 0) / drawn))
    return max(float(np.clip(c, .5 * lucky, 1.2 * lucky)), .5), max(s2, .05)


def margins(page):
    """Where the hidden text block starts and ends across the page: the places where the rows, against the paper
    between them, change the most. Both darkness and roughness count, next to the edge and over a wider stretch."""
    w, x = page.w, np.arange(page.w + 1)
    starts, ends = np.zeros(w + 1), np.zeros(w + 1)
    for f in (page.g, page.g ** 2):
        sums = np.zeros((4, w))                 # on the rows: total and visible, between them: total and visible
        for b in page.lines.values():
            y = int(b / 2)
            for i, top, end in ((0, -13, 2), (2, 7, 13), (2, -26, -20)):
                s = slice(max(0, y + top), max(0, y + end))
                sums[i] += (f[s] * page.vis[s]).sum(0)
                sums[i + 1] += page.vis[s].sum(0)
        run = np.c_[np.zeros(4), np.cumsum(sums, 1)]

        def excess(i, j):
            on, n, off, m = run[:, np.clip(j, 0, w)] - run[:, np.clip(i, 0, w)]
            ok = (n > 60) & (m > 40)
            return np.where(ok, on / np.maximum(n, 1) - off / np.maximum(m, 1), 0), np.where(ok, n, 0)

        def step(inside, outside):
            (a, n), (b, m) = inside, outside
            m = np.maximum(m, 200)
            v = (a - b) * np.sqrt(n * m / (n + m))
            return v / max(float(v.std()), 1e-9)
        for near in (70, 300):
            starts += step(excess(x - near, x), excess(x, x + 60))
            ends += step(excess(x, x + near), excess(x - 60, x))
    start, end = int(.6 * w), int(.4 * w)
    return sorted((page.px(start + int(np.argmax(starts[start:w - 4]))), page.px(4 + int(np.argmax(ends[4:end])))))


# ------------------------------------------------------------------ command: test
CONTROLS = ASSETS / "control_sentences.txt"


def parse_phrases(path, lines):
    """Rows look like 'L4: words...' or 'L4 right=1220-1244 left=90-114: words...'"""
    out = []
    for row in Path(path).read_text("utf-8-sig").splitlines():
        if not row.strip() or row.lstrip().startswith("#"):
            continue
        m = re.match(r"\s*([\w-]+|\?)((?:\s+(?:right|left)=\d+(?:-\d+)?)*)\s*:\s*(\S.*)", row)
        if not m or (m.group(1) != "?" and m.group(1) not in lines):
            sys.exit(tr(f"Can't use this row (line names: {', '.join(lines)}, or ? for any line):\n  {row}", f"سطر غير صالح (أسماء الأسطر: {', '.join(lines)}، أو ? لأي سطر):\n  {row}"))
        lim = {}
        for k, x, y in re.findall(r"(right|left)=(\d+)(?:-(\d+))?", m.group(2)):
            lim[k] = (int(x), int(y)) if y else (int(x) - 12, int(x) + 12)
        out.append(dict(line=m.group(1), text=m.group(3).strip(), **lim))
    if not out:
        sys.exit(tr(f"No phrases in {path}", f"لا توجد عبارات في الملف: {path}"))
    return out


def judge(own, elsewhere, unrelated, shuffled):
    rival = max(elsewhere, unrelated)
    if own >= 40 and own - rival >= 40 and own >= 1.8 * max(rival, 1):
        if shuffled is not None and own - shuffled < 15:
            return "words fit, order unclear"
        return "SUPPORTED"
    if own - rival >= 15 and own >= 20:
        return "possible, not proven"
    return "NOT supported"


def evaluate(page, item, sentences, shuffles=12):
    rng = random.Random(5)              # its own for each phrase, so other rows in the file change nothing
    lim = dict(right=item.get("right"), left=item.get("left"))
    anywhere = item["line"] == "?"
    if anywhere:                        # the rivals then get the same freedom to pick a line
        found = [(f[0], l) for l in page.lines for f in [page.fit(item["text"], l, **lim)] if f]
        if not found:
            return None
        item = dict(item, line=max(found)[1])
    own = page.fit(item["text"], item["line"], **lim)
    if own is None:
        return None
    other = [(f[0], l) for l in page.lines if l != item["line"]
             for f in [page.fit(item["text"], l, **lim)] if f]
    b, u, shuf, unrel = max(other)[0] if other else 0., None, [], []
    words = item["text"].split()
    # a phrase that already failed needs no more rivals, and most phrases fail here
    failed = judge(own[0], b, 0., None) == "NOT supported"
    if len(words) > 1 and not failed:
        for _ in range(shuffles):
            w = words[:]
            rng.shuffle(w)
            if w != words:
                f = page.fit(" ".join(w), item["line"], **lim)
                if f:
                    shuf.append(f[0])
    size = page.drawer.width(item["text"])
    for s in sentences if not failed else []:
        w = s.split()
        n = min(range(1, len(w) + 1), key=lambda k: abs(page.drawer.width(" ".join(w[:k])) - size))
        for l in (page.lines if anywhere else [item["line"]]):
            f = page.fit(" ".join(w[:n]), l, **lim)
            if f:
                unrel.append(f[0])
    if not failed:
        u = max(unrel) if unrel else 0.
    res = dict(line=item["line"], text=item["text"], points=own[0], gap=own[1], words=own[2],
               best_other_line=round(b, 1), other_line=max(other)[1] if other else None,
               best_unrelated=None if u is None else round(u, 1), best_shuffled=round(max(shuf), 1) if shuf else None)
    res["verdict"] = judge(own[0], b, u or 0., res["best_shuffled"])
    res["marked"] = " ".join(w if s >= 10 else f"[{w}]" for w, _, _, s in own[2])
    res["setup"] = page.setup()
    return res


def cmd_test(a):
    page = Page(a.work)
    if not page.lines or page.drawer is None:
        sys.exit(tr("Run fontfit and lines first", "نفّذ خطوتي fontfit وlines أولاً"))
    items = parse_phrases(a.phrases, page.lines)
    src = Path(a.controls) if a.controls else CONTROLS
    sentences = [s.strip() for s in src.read_text("utf-8-sig").splitlines() if s.strip() and not s.startswith("#")]
    sentences = [s for s in sentences if all(page.drawer.fonts[0].covers(w) for w in s.split())]
    if not sentences:
        sys.exit(tr("No control sentences in this script. Pass a file of ordinary sentences with --controls", "لا توجد جمل مقارنة بهذه الكتابة. حدّد ملف جمل عادية بالخيار --controls"))
    out = []
    if UI == "en":
        print("line     points | same words    unrelated   same words | verdict")
        print("                | other lines   sentences   shuffled   |")
    for it in items:
        lost = [w for w in it["text"].split() if not page.drawer.able(core(w))]
        if lost:
            print(tr(f"{it['line']:<8} NOT tested, the fonts lack characters of: {' '.join(lost)}   Leave them out, or give fontfit a font that has them",
                     f"السطر {it['line']}: لم تُختبر العبارة، فالخطوط المستخدمة تنقصها حروف أو أرقام في: {' '.join(lost)}. احذفها أو حدّد لخطوة fontfit خطاً يحتويها"))
            continue
        r = evaluate(page, it, sentences)
        if r is None:
            print(tr(f"{it['line']:<8} doesn't fit in the space given: {it['text']}", f"لا تتسع المساحة لهذه العبارة: {it['text']}"))
            continue
        out.append(r)
        sh, un = ("-" if r[k] is None else f"{r[k]:.0f}" for k in ("best_shuffled", "best_unrelated"))
        each = "  ".join(f"{w} {p:.0f}" for w, _, _, p in r["words"])
        if UI == "en":
            print(f"{r['line']:<8} {r['points']:6.0f} | {r['best_other_line']:7.0f}     {un:>8}   {sh:>8}   | {r['verdict']}")
            print(f"         {r['marked']}")
            print(f"         x={r['words'][0][1]} to {r['words'][-1][2]}, points: {each}", flush=True)
        else:
            print(f"السطر {r['line']}: {verdict_name(r['verdict'])}، النقاط {r['points']:.0f}")
            print(f"    {r['marked']}")
            print(f"    للمقارنة: على سطر آخر \u200e{r['best_other_line']:.0f}، جملة لا صلة لها \u200e{un}، "
                  f"الكلمات بعد خلطها \u200e{sh}")
            print(f"    الموضع من {r['words'][0][1]} إلى {r['words'][-1][2]}، نقاط كل كلمة: {each}", flush=True)
    dst = page.dir / (a.save or "results.json")
    dst.write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")
    print(tr(f"\n[ ] marks a word with little visible support of its own, - a rival not needed because the phrase already failed. Saved to {dst}", f"\nالكلمات بين معقوفين ضعيفة الأثر بمفردها، والعلامة - تعني مقارنة لم تلزم لأن العبارة لم تنجح أصلاً. حُفظت النتائج في: {dst}"))


# ------------------------------------------------------------------ command: rank
def cmd_rank(a):
    """Many phrases against every line, each compared with others of its own width."""
    page = Page(a.work)
    names = check_line(page, a, several=True)
    rows = lambda src: [" ".join(s.split()) for s in Path(src).read_text("utf-8-sig").splitlines() if s.strip() and s[0] != "#"]
    able = lambda s: all(page.drawer.able(core(w)) for w in s.split())
    given = list(dict.fromkeys(rows(a.phrases)))
    mine = [s for s in given if able(s)]
    if len(mine) < len(given):
        print(tr(f"{len(given) - len(mine)} of {len(given)} phrases left out, the fonts lack some of their characters. Give fontfit a font that has them",
                 f"استُبعدت {len(given) - len(mine)} من {len(given)} عبارة لأن الخطوط المستخدمة تنقصها بعض حروفها. حدّد لخطوة fontfit خطاً يحتويها"))
    others = [s for s in rows(CONTROLS) if able(s)]
    if not mine or len(mine) + len(others) < 20:
        sys.exit(tr("Too few phrases to compare. Write at least 20", "العبارات قليلة ولا تكفي للمقارنة. اكتب 20 على الأقل"))
    # without a start given, a phrase may begin anywhere on the side where reading starts
    span = (page.px(int(.6 * page.w)), page.px(page.w - 1)) if a.right is None else (a.right - 12, a.right + 12)
    plain = {s: " ".join(filter(None, map(core, s.split()))) for s in mine + others}
    vocab = sorted({w for s in plain.values() for w in s.split()})
    points, width = score_vocabulary(page, names, vocab)
    for k in names:
        page.cache = {(w, k): [(width[i * 3 + j], points[k][i * 3 + j].astype(np.float32) + STRETCH[j][1]) for j in range(3)] for i, w in enumerate(vocab)}
        found = {s: page.openings(t, k, span) for s, t in plain.items()}
        ends, pts = np.array([o for f in found.values() for o in f] or [(0, 0)]).T
        best = []
        for s in mine:
            for n, (c, p) in enumerate(found[s], 1):
                if n >= min(3, len(s.split())):
                    near = pts[np.argsort(np.abs(ends - c))[:60]]
                    best.append(((p - near.mean()) / (near.std() + 6), p, n, s))
        print(tr(f"{k}   lead over phrases of the same width, points, words that fit | the rest of the phrase",
                 f"السطر {k}: التفوق على عبارات بالعرض نفسه، ثم النقاط، ثم الكلمات المطابقة | بقية العبارة"))
        seen, shown = set(), 0
        for z, p, n, s in sorted(best, reverse=True):
            w = s.split()
            if s in seen or " ".join(w[:n]) in seen:
                continue
            seen |= {s, " ".join(w[:n])}
            shown += 1
            print(f"  {z:4.1f}  {p:4.0f}  {' '.join(w[:n])}" + (f" | {' '.join(w[n:])}" if w[n:] else ""), flush=True)
            if shown >= a.top:
                break
    print(tr("Leads only: among hundreds of wrong phrases the best one reaches a lead of 3 to 5. Put anything promising through `test`.",
             "هذه اقتراحات لا نتائج: أفضل عبارة خاطئة بين مئات العبارات يصل تفوقها إلى 3 أو 5. اختبر ما يبدو واعداً بالأمر test"))


# ------------------------------------------------------------------ command: words
def check_line(page, a, several=False):
    """Stop early when the line or its limits can't be used."""
    if not page.lines or page.drawer is None:
        sys.exit(tr("Run fontfit and lines first", "نفّذ خطوتي fontfit وlines أولاً"))
    names = [a.line] if not several else list(page.lines) if a.line == "all" else a.line.split(",")
    unknown = ", ".join(k for k in names if k not in page.lines)
    if unknown:
        sys.exit(tr(f"No line {unknown}. Line names: {', '.join(page.lines)}", f"لا يوجد سطر باسم {unknown}. أسماء الأسطر: {', '.join(page.lines)}"))
    if any(x is not None and not 0 <= x <= page.w * 2 for x in (a.right, getattr(a, "left", None))):
        sys.exit(tr(f"--right and --left must be between 0 and {page.w * 2}", f"يجب أن تكون قيمتا --right و--left بين 0 و{page.w * 2}"))
    return names


def cmd_words(a):
    page = Page(a.work)
    check_line(page, a)
    lang = language_for(page.case)
    if lang is None:
        sys.exit(tr("This needs a word list. See build_words.py", "هذه الخطوة تحتاج إلى قائمة كلمات. راجع build_words.py"))
    r, l = page.col(a.right), page.col(a.left)
    want = r - l
    if want < 6:
        sys.exit(tr("--right must be where reading starts and --left where it ends",
                    "يجب أن يكون --right موضع بداية الكلمة و--left موضع نهايتها") if not page.flipped else
                 tr("Reading runs from left to right on this page: --right must be its start and --left its end",
                    "اتجاه القراءة في هذه الصفحة من اليسار إلى اليمين: اجعل --right موضع البداية و--left موضع النهاية"))
    before = [0, 0] + (lang.ids(a.before) if a.before else [])
    strip = page.strip(page.lines[a.line])
    font = page.drawer.fonts[0]
    ids = [i for i in range(1, min(a.vocab, len(lang.words))) if font.covers(lang.words[i])]
    near = [i for i in ids if abs(font.width(lang.words[i]) * .5 - want) <= .1 * want + a.slack]
    near = [i for i in near if abs(page.drawer.width(lang.words[i]) - want) <= .06 * want + a.slack]
    groups = {}
    for i in near:
        for (w, t), (_, pen) in zip(page.drawer.templates(lang.words[i]), STRETCH):
            groups.setdefault((w, t.shape[1]), []).append((i, t, pen))
    best = {}
    for (w, cols), group in groups.items():
        xs = [right - w - PAD for right in range(r - a.slack, r + a.slack + 1) if abs(right - w - l) <= a.slack + 1]
        xs = [x for x in xs if 0 <= x <= page.w - cols]
        if xs:
            for (i, _, pen), s in zip(group, page.points_at([t for _, t, _ in group], strip, xs).max(1)):
                best[i] = max(best.get(i, -1e9), float(s) - pen)
    ids = np.array(list(best))
    if not len(ids):
        sys.exit(tr("No word in the list has that width", "لا توجد في القائمة كلمة بهذا العرض"))
    fit = np.array([best[i] for i in ids])
    lp = lang.logp(before[-2], before[-1], ids)
    total = fit + a.weight * lp
    if a.after:
        nxt = lang.ids(a.after)[0]
        o = np.argsort(-total)[:400]
        ids, fit, total = ids[o], fit[o], total[o]
        total = total + a.weight * np.array([lang.logp(before[-1], int(i), np.array([nxt]))[0] for i in ids])
    print(tr(f"{len(best)} words of about this width. Points = fit to the trace alone.", f"عدد الكلمات المقاربة لهذا العرض: {len(best)}. النقاط تقيس التطابق مع الأثر وحده"))
    for j in np.argsort(-total)[:a.top]:
        print(f"  {fit[j]:6.1f}  {lang.words[int(ids[j])]}")
    print(tr("Many words can fit one gap. Treat this as a list of ideas, then use `test` on the whole phrase.", "قد تناسب كلمات كثيرة فراغاً واحداً. اعتبرها أفكاراً، ثم اختبر العبارة كاملة بالأمر test"))


# ------------------------------------------------------------------ command: read
def row_shapes(samples, n):
    """The n row profiles that rebuild the sample templates best."""
    a = np.concatenate(samples, 1)
    return np.linalg.eigh(a @ a.T)[1][:, -n:].T.astype(np.float32)


def score_vocabulary(page, lines, words, n=14):
    """Points for every word, stretch and column of each line. Templates are squeezed from 44 rows to n
    row shapes first, which changes the points by a percent or so and saves most of the time."""
    some = [t for w in words[::max(1, len(words) // 400)] for _, t in page.drawer.templates(w)]
    ink, sq = row_shapes(some, n), row_shapes([t * t for t in some], n)
    win = [(np.tensordot(ink, g, 1), np.tensordot(sq, v, 1)) for g, v in (page.window(page.lines[k]) for k in lines)]
    out = {k: np.full((len(words) * 3, page.w), -99., np.float16) for k in lines}
    width = np.zeros(len(words) * 3, int)

    def score(first, got):
        cols = max(t.shape[1] for _, t in got)
        a, b = np.zeros((len(got), n, cols), np.float32), np.zeros((len(got), n, cols), np.float32)
        for i, (w, t) in enumerate(got):
            width[first * 3 + i] = w
            a[i, :, :t.shape[1]], b[i, :, :t.shape[1]] = ink @ t, sq @ (t * t)
        fa, fb = np.conj(sfft.rfft(a, page.n)), np.conj(sfft.rfft(b, page.n))
        for k, (g, v) in zip(lines, win):
            cov = sfft.irfft(np.einsum("irf,rf->if", fa, g), page.n)
            vt = np.maximum(sfft.irfft(np.einsum("irf,rf->if", fb, v), page.n), 0)
            pts = page.points(cov, vt)
            for i, (_, t) in enumerate(got):
                m = page.w - t.shape[1] + 1
                if m > 0:
                    out[k][first * 3 + i, :m] = pts[i, :m] - STRETCH[i % 3][1]
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        # drawing stays on this thread (the font library isn't made for several), matching runs beside it
        jobs = [pool.submit(score, i, [x for w in words[i:i + 80] for x in page.drawer.templates(w)]) for i in range(0, len(words), 80)]
        for job in jobs:
            job.result()
    return out, width


def decode(page, lang, s, width, ids, start, stop, gap, weight=1., keep=30, tol=2, end_slack=8, n=30, start_slack=6, before=()):
    """Beam search over word sequences between two columns, each known only to within its slack."""
    a0, b0 = ([0, 0] + list(before))[-2:]
    size = page.w
    slots, order = [[] for _ in range(size + 80)], itertools.count()      # order settles ties
    first = min(start + start_slack, size - 1)
    for r in range(max(start - start_slack, 0), first + 1):
        slots[r + gap].append((-.9 * abs(r - start) / start_slack, next(order), 0., a0, b0, None))
    rows = np.arange(len(width))
    word = np.repeat(ids, 3)
    prior = np.log(lang.p1[word])
    for r in range(first, stop - end_slack, -1):
        pool = [(h[0] - .4 * abs(g - gap), h) for g in range(max(1, gap - tol), gap + tol + 1) for h in slots[r + g]]
        if not pool:
            continue
        pool.sort(key=lambda t: -t[0])
        seen, beam = set(), []
        for sc, h in pool:
            if (h[3], h[4]) not in seen:
                seen.add((h[3], h[4]))
                beam.append((sc, h))
                if len(beam) >= keep:
                    break
        x = r - width - PAD
        ok = (x >= 0) & (x < size)
        a = np.full(len(width), -99., np.float32)
        a[ok] = s[rows[ok], x[ok]]
        k = min(600, len(a) - 1)
        c = np.union1d(np.argpartition(-(a + weight * prior), k)[:k], np.argpartition(-a, k // 2)[:k // 2])
        c = c[a[c] > -60]
        if not len(c):
            continue
        cid, ca, cl = word[c], a[c], r - width[c]
        for sc, h in beam:
            lp = lang.logp(h[3], h[4], cid)
            t = sc + ca + weight * lp
            for j in np.argpartition(-t, min(60, len(t) - 1))[:60]:
                e = int(cl[j])
                if e < stop - end_slack:
                    continue
                lst = slots[e]
                full = len(lst) >= keep * 3
                if not full or lst[0][0] < t[j]:
                    (heapq.heapreplace if full else heapq.heappush)(
                        lst, (float(t[j]), next(order), h[2] + float(ca[j]), h[4], int(cid[j]), h))
    done = [(h[0] - .1 * abs(e - stop), h) for e in range(max(0, stop - end_slack), stop + end_slack + 1)
            for h in slots[e] if h[5]]
    done.sort(key=lambda t: -t[0])
    out, seen = [], set()
    for sc, h in done:
        words, g = [], h
        while g[5]:
            words.append((lang.words[g[4]], g[2] - g[5][2]))
            g = g[5]
        words.reverse()
        text = " ".join(w for w, _ in words)
        if text not in seen:
            seen.add(text)
            out.append((sc, h[2], text, [round(p) for _, p in words]))
            if len(out) >= n:
                break
    return out


def cmd_read(a):
    names = check_line(Page(a.work), a, several=True)
    jobs = max(1, min(6, (os.cpu_count() or 1) // 3, len(names)))
    if jobs == 1:
        for text in read_lines(a, names):
            print(text, flush=True)
    else:
        # neighbouring lines go to different processes, and the answers are printed in the order of the page
        with ProcessPoolExecutor(jobs) as pool:
            done = list(pool.map(read_lines, [a] * jobs, [names[i::jobs] for i in range(jobs)]))
        for i in range(len(names)):
            print(done[i % jobs][i // jobs], flush=True)
    print(tr("Leads only: on badly hidden lines this produces fluent nonsense. Put anything promising through `test`.", "هذه اقتراحات لا نتائج: قد تكون الجملة سليمة لغوياً وغير موجودة في الصفحة. اختبرها بالأمر test"))


def read_lines(a, names):
    """The automatic readings of some lines, as one printable text for each."""
    page = Page(a.work)
    bias = Path(a.phrases).read_text("utf-8-sig").splitlines() if a.phrases else None
    lang = language_for(page.case, bias)
    if lang is None:
        sys.exit(tr("This needs a word list. See build_words.py", "هذه الخطوة تحتاج إلى قائمة كلمات. راجع build_words.py"))
    m = page.case.get("margins", [60, page.w * 2 - 60])
    first, last = (m[0], m[1]) if page.flipped else (m[1], m[0])
    start = page.col(a.right if a.right is not None else first)
    stop = page.col(a.left if a.left is not None else last)
    # the common words, and every word of the user's and the bundled sentences however rare it is
    pool = sorted({*range(1, min(a.vocab, lang.size)), *np.flatnonzero(lang.b1).tolist(), *range(lang.size, len(lang.words))})
    font = page.drawer.fonts[0]
    pool = [i for i in pool if font.covers(lang.words[i]) and page.drawer.width(lang.words[i]) >= 5]
    points, before, texts = {}, lang.ids(a.before) if a.before else (), []
    for i, k in enumerate(names):
        if i % 6 == 0:                  # six lines at a time share the work and still fit in memory
            points, width = score_vocabulary(page, names[i:i + 6], [lang.words[j] for j in pool])
        rows, seen = [], set()
        for gap in [int(g) for g in a.gaps.split(",")]:
            # the measured margins are rough, and lines may begin with a number or end early
            rows += decode(page, lang, points[k], width, np.array(pool), start, stop, gap, a.weight, tol=5, before=before,
                           start_slack=40 if a.right is None else 6, end_slack=40 if a.left is None else 8)
        rows.sort(key=lambda t: -t[0])
        out = [tr(f"Best automatic readings of {k} (points = fit to the trace alone)", f"أفضل القراءات الآلية للسطر {k} (النقاط تقيس التطابق مع الأثر)")]
        for _, ac, t, each in rows:
            if t in seen:
                continue
            seen.add(t)
            out.append(tr(f"  {ac:6.0f}  {t}", f"  النقاط {ac:.0f}: {t}"))
            if len(seen) >= a.top:
                break
        strong = {}
        for *_, t, each in rows[:12]:
            for w, p in zip(t.split(), each):
                strong[w] = max(strong.get(w, 0), p)
        strong = sorted(((p, w) for w, p in strong.items() if p >= 15 and len(w) > 3), reverse=True)[:8]
        if strong:
            out.append(tr("  clearest single words: ", "  أوضح الكلمات منفردة: ") + "  ".join(f"{w} {p}" for p, w in strong))
        if not seen:
            out.append(tr("  nothing fitted between those edges", "  لا توجد قراءة مناسبة بين هذين الحدّين"))
        texts.append("\n".join(out))
    return texts


# ------------------------------------------------------------------ command: picture
def draw_reading(font, words, width, height, base, x0):
    layer = np.zeros((height, width), np.float32)
    for w, xr, xl, _ in words:
        l, r = min(xr, xl), max(xr, xl)
        pic = cv2.resize(font.draw(w), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        k = (r - l) / max(font.width(w), 1)
        m = np.float32([[k, 0, l - x0 - 2 * PAD * k], [0, 1, base - 2 * (UP + 6)]])
        layer = np.maximum(layer, cv2.warpAffine(pic, m, (width, height)))
    return np.clip(layer, 0, 1)


# ------------------------------------------------------------------ colours: how sure every word is
class Row:
    """One hidden line of a reading: its words, and "..." for any unread stretch.
    Each word can be scored with the rest of the line in its best place."""
    GAPS = np.arange(3, 13)

    def __init__(self, page, parts, right=None, left=None, tol=2, even=.3):
        self.size, self.parts, self.wobble = page.w + 40, parts, [(d, even * d * d) for d in range(-tol, tol + 1)]
        def edge(lim):
            a, b = sorted((page.col(lim[0]), page.col(lim[1]))) if lim else (0, self.size - 1)
            e = np.full((len(self.GAPS), self.size), -1e9, np.float32)
            e[:, max(a, 0):max(b, 0) + 1] = 0
            return e
        self.ends = edge(right), edge(left)

    def cross(self, e, part, scores, way):
        """Cross one part: way -1 from its start to its end, 1 back."""
        if part == "...":
            return np.maximum.accumulate(e[:, ::way], 1)[:, ::way]
        out = np.full_like(e, -1e9)
        for w, s in scores[part]:
            n = min(len(s), self.size - w - PAD)
            if n > 0:
                near, far = slice(PAD, PAD + n), slice(w + PAD, w + PAD + n)
                src, dst = (far, near) if way < 0 else (near, far)
                np.maximum(out[:, dst], e[:, src] + s[:n], out=out[:, dst])
        return out

    def space(self, e, way):
        """Cross one word space."""
        out = np.full_like(e, -1e9)
        for i, gap in enumerate(self.GAPS):
            for d, cost in self.wobble:
                k = gap + d
                if way < 0:
                    np.maximum(out[i, :-k], e[i, k:] - cost, out=out[i, :-k])
                else:
                    np.maximum(out[i, k:], e[i, :-k] - cost, out=out[i, k:])
        return out

    def solve(self, scores):
        """Total of the line, and for every part the room it has: what the rest scores for each start and end."""
        starts, ends = [self.ends[0]], [self.ends[1]]
        for q in self.parts:
            last = self.cross(starts[-1], q, scores, -1)
            starts.append(self.space(last, -1))
        for q in self.parts[::-1]:
            first = self.cross(ends[-1], q, scores, 1)
            ends.append(self.space(first, 1))
        self.starts, self.stops = starts[:-1], ends[-2::-1]
        self.reach = int((first + self.ends[0]).max(0).argmax()), int((last + self.ends[1]).max(0).argmax())
        return float((last + self.ends[1]).max())

    def place(self, i, w, table):
        """Best total for each row of `table` (words of one width) standing in part i, and the column it ends at."""
        n = min(table.shape[1], self.size - w - PAD)
        total = table[:, :n].astype(np.float32) + (self.starts[i][:, w + PAD:w + PAD + n] + self.stops[i][:, PAD:PAD + n]).max(0)
        return total.max(1), total.argmax(1) + PAD


def parse_reading(text):
    """Words of a row with True, guesses in [brackets] with False, "..." for what is unread."""
    out = []
    for q in re.findall(r"\[[^\]]*\]|[^\s\[]+", text):
        guess, q = q[0] == "[", q.strip("[] ")
        if guess and q in ("...", "\u2026", "?", "\u061f", "unreadable", "\u063a\u064a\u0631 \u0645\u0642\u0631\u0648\u0621"):
            out.append(("...", False))
        elif not out or not re.fullmatch(r"[.,\u060c:;\u061b]+", q):
            out += [(w, not guess) for w in q.split()]
    return out


def rate_reading(page, path, vocab=20000):
    """Place every word of a finished reading and compare it with ordinary words of its width in the same place."""
    lang, rows = language_for(page.case), []
    if not page.lines or page.drawer is None:
        sys.exit(tr("Run fontfit and lines first", "نفّذ خطوتي fontfit وlines أولاً"))
    if lang is None:
        sys.exit(tr("This needs a word list. See build_words.py", "هذه الخطوة تحتاج إلى قائمة كلمات. راجع build_words.py"))
    for it in parse_phrases(path, page.lines):
        parts = parse_reading(it["text"])
        bad = [w for w, _ in parts if w != "..." and not page.drawer.able(core(w))]
        if bad or it["line"] == "?":
            print(tr(f"{it['line']}: left out. " + (f"The fonts lack characters of: {' '.join(bad)}" if bad else "Give the line by name"),
                     f"السطر {it['line']}: لم يُحسب. " + (f"تنقص الخطوط حروف في: {' '.join(bad)}" if bad else "حدّد اسم السطر")))
        elif any(w != "..." for w, _ in parts):
            rows.append(dict(it, parts=[w for w, _ in parts], sure=[s for _, s in parts]))
    if not rows:
        sys.exit(tr("No words to rate", "لا توجد كلمات لتقييمها"))
    names, mine = list(dict.fromkeys(r["line"] for r in rows)), sorted({w for r in rows for w in r["parts"] if w != "..."})
    line = lambda r: Row(page, r["parts"], r.get("right"), r.get("left"))
    def scores(words, table, width):
        at = {w: i for i, w in enumerate(words)}
        return {w: [with_marks(w, int(width[i]), table[i].astype(np.float32)) for i in range(at[core(w)] * 3, at[core(w)] * 3 + 3)] for w in mine}

    # the words settle the exact height of their row: a few pixels off is enough to lose a line
    base, steps, known = dict(page.lines), range(-8, 9, 2), sorted({core(w) for w in mine})
    page.lines = {f"{k}@{d}": base[k] + d for k in names for d in steps}
    table, width = score_vocabulary(page, list(page.lines), known)
    page.lines = base
    for k in names:
        total = {d: sum(line(r).solve(scores(known, table[f"{k}@{d}"], width)) for r in rows if r["line"] == k and len(r["parts"]) > 1) for d in steps}
        best = max(total, key=total.get)
        page.lines[k] += best if total[best] > total[0] + 5 else 0

    ordinary = [w for w in lang.words[1:vocab] if page.drawer.fonts[0].covers(w)]
    words = list(dict.fromkeys(ordinary + known))
    table, width = score_vocabulary(page, names, words)
    at, wide, out = {w: i for i, w in enumerate(words)}, width.reshape(-1, 3), []
    for r in rows:
        t, row = table[r["line"]], line(r)
        got = scores(words, t, width)
        if row.solve(got) < -1e8:
            print(tr(f"{r['line']}: the words don't fit in the space given", f"السطر {r['line']}: لا تتسع المساحة لهذه الكلمات"))
            continue
        rated = []
        for i, (word, sure) in enumerate(zip(r["parts"], r["sure"])):
            if word == "...":
                continue
            best, end, w = max((float(p[0]), int(e[0]), w) for w, s in got[word] for p, e in [row.place(i, w, s[None])])
            k = at[core(word)]
            like = np.flatnonzero(np.abs(wide[:len(ordinary), 0] - wide[k, 0]) <= max(1, .06 * wide[k, 0]))
            like, rival = like[like != k], -1e9
            for j in range(3):
                for v in np.unique(wide[like, j]):
                    rival = max(rival, float(row.place(i, int(v), t[like[wide[like, j] == v] * 3 + j])[0].max()))
            rated.append(dict(word=word, x=[page.px(end + w), page.px(end)], sure=sure, lead=round(best - rival, 1)))
        out.append(dict(line=r["line"], height=page.lines[r["line"]], x=[page.px(c) for c in row.reach], words=rated))
    return out


# how sure a word is: the colour of the line under it, blue-green-red order
SURE = dict(green=(70, 150, 30), blue=(200, 110, 20), orange=(0, 140, 245), red=(40, 40, 215), grey=(190, 190, 190))


def sureness(word):
    """Green and blue stand in the text as they are, orange and red in brackets. The lead splits each pair."""
    limit, names = (-2, ("green", "blue")) if word["sure"] else (-4, ("orange", "red"))
    return names[word["lead"] < limit]


def draw_colours(page, rows):
    """Every line of a reading under its trace, with a coloured line under each word."""
    view = enhanced(page)[:, ::-1 if page.on_back else 1]
    size, place = view.shape[1], lambda x: 2 * page.w - x if page.on_back else x
    texts = [(tr("Trace on top, the reading below. The line under a word says how sure it is:",
                 "الأثر في الأعلى والقراءة تحته، والخط تحت الكلمة يبيّن مدى الثقة بها"), (30, 30, 30)),
             (tr("green: almost sure", "أخضر، شبه مؤكدة"), SURE["green"]), (tr("blue: likely", "أزرق، مرجّحة"), SURE["blue"]),
             (tr("orange: a guess, more often right than wrong", "برتقالي، تخمين يصيب أكثر مما يخطئ"), SURE["orange"]),
             (tr("red: a weak guess, wrong about half of the time", "أحمر، تخمين ضعيف يخطئ في نصف الحالات تقريباً"), SURE["red"]),
             (tr("grey: not read", "رمادي، غير مقروء"), (120, 120, 120))]
    head = np.full((14 + 40 * len(texts), size, 3), 255, np.uint8)
    for i, (text, colour) in enumerate(texts):
        caption(head, text, 36 + 40 * i, 28 if i else 32, colour)
    strips, (left, right) = [head], page.case.get("margins", [60, page.w * 2 - 60])
    for r in sorted(rows, key=lambda r: r["height"]):
        y, top, low = int(r["height"]), np.full((80, size, 3), 255, np.uint8), np.full((76, size, 3), 255, np.float32)
        s, e = max(0, y - 52), min(len(view), y + 28)
        top[s - y + 52:e - y + 52] = view[s:e]
        a, b = sorted(place(min(max(x, left), right)) for x in r["x"])
        low[64:70, a:b] = SURE["grey"]
        spans = [sorted(map(place, w["x"])) for w in r["words"]]
        for a, b in spans:
            low[60:74, max(a - 20, 0):b + 20] = 255
        for w, (a, b) in zip(r["words"], spans):
            low[62:71, max(a, 0):b] = SURE[sureness(w)]
        ink = draw_reading(page.drawer.fonts[0], [(core(w["word"]), *map(place, w["x"]), 0) for w in r["words"]], size, 76, 42, 0)[..., None]
        strips += [top, (low * (1 - ink) + 30 * ink).astype(np.uint8), np.full((10, size, 3), 235, np.uint8)]
    return np.vstack(strips)


def cmd_picture(a):
    page = Page(a.work)
    if a.reading:
        dst = page.dir / (a.save or "reading.png")
        write_image(dst, draw_colours(page, rate_reading(page, a.reading)))
        print(tr(f"Saved {dst}", f"حُفظت الصورة في: {dst}"))
        return
    res = json.loads((page.dir / a.results).read_text("utf-8-sig"))
    if any(r.get("setup") != page.setup() for r in res):
        sys.exit(tr(f"{a.results} is older than the current lines or fonts. Run test again first", f"نتائج الملف {a.results} أقدم من الأسطر أو الخطوط الحالية. أعد تنفيذ خطوة test أولاً"))
    if a.supported_only:
        res = [r for r in res if r["verdict"] == "SUPPORTED"]
    if not res:
        sys.exit(tr("Nothing to draw", "لا يوجد ما يُرسم"))
    view = page.view[:, ::-1] if page.on_back else page.view
    x0, x1, strips = 0, view.shape[1], []
    font = page.drawer.fonts[0]
    soft = cv2.GaussianBlur(view, (0, 0), 1.7)
    gain = a.gain or min(7.5, 150 / max(page.case.get("trace", {}).get("strength", 1), 1))
    for r in res:
        y = int(page.lines[r["line"]])
        c = np.full((80, x1 - x0), 0, np.float32)
        s, e = max(0, y - 52), min(view.shape[0], y + 28)
        c[s - (y - 52):s - (y - 52) + e - s] = soft[s:e, x0:x1]
        top = cv2.cvtColor(np.clip(222 + gain * c, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
        low = np.full((76, x1 - x0, 3), 255, np.float32)
        good = [w for w in r["words"] if w[3] >= 10]
        weak = [w for w in r["words"] if w[3] < 10]
        words = lambda ws: [(w, 2 * page.w - p, 2 * page.w - q, v) for w, p, q, v in ws] if page.on_back else ws
        for ws, col in ((good, (60, 110, 20)), (weak, (0, 100, 190))):
            layer = draw_reading(font, words(ws), x1 - x0, 76, 48, x0)[..., None]
            low = low * (1 - layer) + np.array(col, np.float32) * layer
        cap = np.full((46, x1 - x0, 3), 255, np.uint8)
        caption(cap, tr(f"{r['line']}   {r['points']:.0f} points   {r['verdict']}",
                        f"السطر {r['line']}، النقاط {r['points']:.0f}، {verdict_name(r['verdict'])}"), 32)
        strips += [cap, top, low.astype(np.uint8), np.full((10, x1 - x0, 3), 235, np.uint8)]
    head = np.full((54, x1 - x0, 3), 255, np.uint8)
    caption(head, tr("Trace on top, matching wording below. Green: supported word. Orange: little visible support.",
                     "الأثر في الأعلى والكلمات المطابقة تحته، الأخضر كلمة مدعومة، والبرتقالي كلمة ضعيفة الأثر"), 36, 32, (30, 30, 30))
    dst = page.dir / (a.save or "comparison.png")
    write_image(dst, np.vstack([head] + strips))
    print(tr(f"Saved {dst}", f"حُفظت الصورة في: {dst}"))


# ------------------------------------------------------------------ command line
ABOUT_AR = """قارئ النصوص المخفية
أداة لقراءة نص مطبوع على ورقة أخرى أو على ظهر الورقة، يظهر أثره الباهت في صورة صفحة مطبوعة"""


def main(argv=None):
    utf8_output()
    if UI != "en":
        words = {"usage: ": "الاستخدام: ", "options": "خيارات", "positional arguments": "المُدخلات",
                 "show this help message and exit": "عرض هذه المساعدة",
                 "the following arguments are required: %s": "هذه المُدخلات مطلوبة: %s"}
        argparse._ = lambda t: words.get(t, t)
    p = argparse.ArgumentParser(description=tr(__doc__, ABOUT_AR), formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--ui", choices=("ar", "en"), default=UI, help=tr("message language", "لغة الرسائل"))
    sub = p.add_subparsers(dest="command", required=True)

    q = sub.add_parser("clean", help=tr("straighten the photo and boost the faint trace", "تعديل الصورة وإبراز الأثر الباهت"))
    q.add_argument("image")
    q.add_argument("--out", default="work")
    q.add_argument("--direction", choices=("rtl", "ltr"), default="rtl", help=tr("reading direction of the hidden text", "اتجاه النص: rtl للعربية وltr للإنجليزية"))
    q.add_argument("--corners", nargs=4, metavar="x,y", help=tr("page corners: top-left top-right bottom-right bottom-left", "زوايا الصفحة: أعلى اليسار، أعلى اليمين، أسفل اليمين، أسفل اليسار"))
    q.add_argument("--room", type=float, default=0., metavar="PERCENT", help=tr("the corners frame the text, not the paper: keep this much more on every side (15 is usual)", "الزوايا تحيط بالنص لا بالورقة: أضف هذه النسبة من كل جهة (15 مناسبة غالباً)"))
    q.add_argument("--width", type=int, default=1500)
    q.add_argument("--rotate", default="auto", help=tr("degrees, or auto", "زاوية التدوير بالدرجات، أو auto"))
    q.set_defaults(run=cmd_clean)

    q = sub.add_parser("look", help=tr("pictures of the trace made for reading by eye", "صور مكبّرة للأثر معدّة للقراءة بالعين"))
    q.add_argument("work")
    q.add_argument("--side", choices=("auto", "separate", "back"), default="auto", help=tr("back unmirrors text printed on the back", "back تعكس الصورة لقراءة نص مطبوع على ظهر الورقة"))
    q.add_argument("--rows", nargs=2, type=int, metavar=("y1", "y2"), help=tr("only this part of the page", "هذا الجزء من الصفحة فقط"))
    q.add_argument("--cols", nargs=2, type=int, metavar=("x1", "x2"), help=tr("only this part of the width", "هذا الجزء من عرض الصفحة فقط"))
    q.add_argument("--zoom", type=float, default=1.5)
    q.add_argument("--soft", type=float, default=1., help=tr("more smooths a grainy trace (try 2)", "قيمة أكبر تنعّم الأثر المحبّب، جرّب 2"))
    q.add_argument("--plain", action="store_true", help=tr("the photo itself with stronger contrast, front print not masked", "الصورة نفسها بتباين أقوى دون إخفاء نص الوجه الأمامي"))
    q.set_defaults(run=cmd_look)

    q = sub.add_parser("fontfit", help=tr("match stand-in fonts to the printed front text", "اختيار خطوط قريبة من خط الوجه الأمامي"))
    q.add_argument("work")
    q.add_argument("--text", required=True, help=tr("file with the front text, rows like 'F3: words...'", "ملف نص الوجه الأمامي، كل سطر بالشكل F3: الكلمات"))
    q.add_argument("--fonts", nargs="+", help=tr("font files to try instead of the bundled ones", "خطوط بديلة عن الخطوط المرفقة"))
    q.add_argument("--keep", type=int, default=4, help=tr("how many fonts to average", "عدد الخطوط المستخدمة معاً"))
    q.add_argument("--keep-shape", action="store_true", help=tr("don't correct leftover tilt", "عدم تصحيح الميلان المتبقي"))
    q.set_defaults(run=cmd_fontfit)

    q = sub.add_parser("lines", help=tr("find the hidden lines and which way round they are", "تحديد الأسطر المخفية وموضعها"))
    q.add_argument("work")
    q.add_argument("--side", choices=("auto", "separate", "back"), default="auto")
    q.add_argument("--threshold", type=float, default=.3, help=tr("lower finds fainter lines", "قيمة أقل تكشف أسطراً أخفت"))
    q.add_argument("--keep-shape", action="store_true", help=tr("do not level sloping or bowed hidden lines", "إبقاء ميلان الأسطر المخفية وتقوّسها كما هو"))
    q.add_argument("--tilt", type=float, help=tr("slope of the hidden lines in degrees, when the one found is wrong (sign as `lines` prints it)", "ميلان الأسطر المخفية بالدرجات إن كان المحسوب خاطئاً (بالإشارة التي يطبعها lines)"))
    q.add_argument("--floor", type=float, default=2.3, help=argparse.SUPPRESS)
    q.set_defaults(run=cmd_lines)

    q = sub.add_parser("test", help=tr("score wording against the trace and against controls", "اختبار عبارات ومقارنتها بعبارات أخرى"))
    q.add_argument("work")
    q.add_argument("phrases", help=tr("file with rows like 'L4: words...', or '?: words...' to search every line", "ملف عبارات، كل سطر بالشكل L4: الكلمات، أو ?: للبحث في كل الأسطر"))
    q.add_argument("--controls", help=tr("file of ordinary unrelated sentences in the same language", "ملف جمل عادية للمقارنة"))
    q.add_argument("--save", help=tr("results file name (default results.json)", "اسم ملف النتائج"))
    q.set_defaults(run=cmd_test)

    q = sub.add_parser("rank", help=tr("rank many phrases on every line, fast (leads only)", "ترتيب عبارات كثيرة على كل سطر بسرعة (اقتراحات فقط)"))
    q.add_argument("work")
    q.add_argument("phrases", help=tr("file of phrases, one per line, no line names", "ملف عبارات، عبارة في كل سطر دون أسماء الأسطر"))
    q.add_argument("--line", default="all", help=tr("one line, several like L4,L7, or all", "سطر واحد، أو عدة أسطر مثل L4,L7، أو all لكل الأسطر"))
    q.add_argument("--right", type=int, help=tr("x where the text starts (default: text margin)", "موضع بداية النص"))
    q.add_argument("--top", type=int, default=5)
    q.set_defaults(run=cmd_rank)

    q = sub.add_parser("words", help=tr("list words that fit one gap", "كلمات تناسب فراغاً واحداً"))
    q.add_argument("work")
    q.add_argument("--line", required=True)
    q.add_argument("--right", type=int, required=True, help=tr("x where the word starts", "موضع بداية الكلمة"))
    q.add_argument("--left", type=int, required=True, help=tr("x where the word ends", "موضع نهاية الكلمة"))
    q.add_argument("--before", help=tr("the words just before the gap", "الكلمات التي تسبق الفراغ"))
    q.add_argument("--after", help=tr("the words just after the gap", "الكلمات التي تلي الفراغ"))
    q.add_argument("--weight", type=float, default=1., help=tr("how much language counts against fit (0 = fit only)", "وزن اللغة مقابل التطابق (0 للتطابق فقط)"))
    q.add_argument("--slack", type=int, default=3, help=tr("how far each edge may move, in half pixels", "هامش السماح عند الأطراف"))
    q.add_argument("--vocab", type=int, default=30000, help=tr("how many of the most common words to try", "عدد الكلمات الشائعة المستخدمة"))
    q.add_argument("--top", type=int, default=25)
    q.set_defaults(run=cmd_words)

    q = sub.add_parser("read", help=tr("suggest readings of a whole line (slow, leads only)", "اقتراح قراءات لسطر كامل"))
    q.add_argument("work")
    q.add_argument("--line", required=True, help=tr("one line, several like L4,L7, or all", "سطر واحد، أو عدة أسطر مثل L4,L7، أو all لكل الأسطر"))
    q.add_argument("--right", type=int, help=tr("x where the text starts (default: text margin)", "موضع بداية النص"))
    q.add_argument("--left", type=int, help=tr("x where the text ends (default: text margin)", "موضع نهاية النص"))
    q.add_argument("--before", help=tr("words already read just before --right, to carry on from them", "كلمات قُرئت قبل --right مباشرة لمتابعة القراءة بعدها"))
    q.add_argument("--gaps", default="7", help=tr("word spacings to try, in half pixels (each also covers +-5)", "المسافات المجرّبة بين الكلمات"))
    q.add_argument("--vocab", type=int, default=30000, help=tr("how many of the most common words to try", "عدد الكلمات الشائعة المستخدمة"))
    q.add_argument("--phrases", help=tr("file of phrases typical for this kind of document", "ملف عبارات شائعة في هذا النوع من الوثائق"))
    q.add_argument("--weight", type=float, default=2.)
    q.add_argument("--top", type=int, default=5)
    q.set_defaults(run=cmd_read)

    q = sub.add_parser("picture", help=tr("draw the trace with the matching wording underneath", "صورة تقارن الأثر بالكلمات المطابقة"))
    q.add_argument("work")
    q.add_argument("--results", default="results.json")
    q.add_argument("--reading", help=tr("a finished reading, rows like 'L4: word [guess] [...]': draws how sure every word is",
                                        "قراءة مكتملة بأسطر مثل L4: كلمة [تخمين] [...]، تُرسم مع مدى الثقة بكل كلمة"))
    q.add_argument("--save")
    q.add_argument("--gain", type=float, help=tr("contrast; follows the strength of the trace if left out", "شدة التباين، وتتبع قوة الأثر إن لم تُحدَّد"))
    q.add_argument("--supported-only", action="store_true")
    q.set_defaults(run=cmd_picture)

    a = p.parse_args(argv)
    try:
        a.run(a)
    except FileNotFoundError as e:
        sys.exit(tr(f"File not found: {e.filename}", f"الملف غير موجود: {e.filename}"))


if __name__ == "__main__":
    main()
