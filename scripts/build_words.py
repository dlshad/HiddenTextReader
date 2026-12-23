#!/usr/bin/env python3
"""Build a word list with word-order statistics for showthrough.py, from your own text.

    python build_words.py mytexts/*.txt --out words_xx.npz

Use it for another language, or to teach the tool the style of a certain kind of document
(contracts, press releases, court forms). A few million words is enough to be useful.
Then add  "language": "words_xx.npz"  to case.json, or drop the file into assets/.

Reads .txt files, .jsonl files (give --field) and .parquet files (give --field, needs pyarrow).
"""
import argparse
import collections
import glob
import json
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from showthrough import tr, utf8_output  # noqa: E402

MARKS = re.compile("[\u064b-\u0652\u0670\u0640]")      # Arabic vowel marks and stretching line
TOKEN = re.compile(r"[^\W\d_]+|[.!?\u061f:;\u061b\n]")
BASE = 1 << 17


def texts(paths, field):
    for p in paths:
        if p.endswith(".parquet"):
            import pyarrow.parquet as pq
            for b in pq.ParquetFile(p).iter_batches(4000, columns=[field]):
                yield from (s for s in b.column(0).to_pylist() if s)
        elif p.endswith(".jsonl"):
            for row in open(p, encoding="utf-8-sig"):
                yield json.loads(row).get(field) or ""
        else:
            yield Path(p).read_text("utf-8-sig", errors="ignore")


def pack(keys, counts):
    """Store sorted keys as steps, and round big counts, so the file compresses well."""
    c = np.asarray(counts, np.float64)
    mag = 10 ** np.maximum(np.floor(np.log10(np.maximum(c, 1))) - 1, 0)
    return np.diff(keys, prepend=0).astype(np.int64), (np.round(c / mag) * mag).astype(np.uint32)


def save(path, words, uni, bi, tri):
    bs, bc = pack(*bi)
    ts, tc = pack(*tri)
    np.savez_compressed(path, words=np.frombuffer("\n".join(words).encode("utf-8"), np.uint8),
                        uni=np.asarray(uni).astype(np.uint32), bi_step=bs, bi_count=bc, tri_step=ts, tri_count=tc,
                        base=np.int64(BASE))


def main():
    utf8_output()
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("files", nargs="+")
    a.add_argument("--out", required=True)
    a.add_argument("--field", default="text")
    a.add_argument("--vocab", type=int, default=90000)
    a.add_argument("--min-count", type=int, default=2, help="drop word pairs and triples rarer than this")
    a = a.parse_args()
    paths = [q for p in a.files for q in sorted(glob.glob(p))]
    if not paths:
        sys.exit(tr("No files matched", "لا توجد ملفات مطابقة"))
    ids, seq = {}, []
    for t in texts(paths, a.field):
        for x in TOKEN.findall(MARKS.sub("", t)):
            seq.append(ids.setdefault(x, len(ids) + 1) if x[0].isalpha() else 0)
        seq.append(0)
    seq = np.array(seq, np.int64)
    count = np.bincount(seq, minlength=len(ids) + 1)
    vocab = min(a.vocab, len(ids), BASE - 2)
    order = np.argsort(-count[1:], kind="stable")[:vocab] + 1
    new = np.full(len(ids) + 1, vocab + 1, np.int64)
    new[0], new[order] = 0, np.arange(1, vocab + 1)
    names = list(ids)
    x = new[seq]
    ok = x <= vocab
    m2 = ok[:-1] & ok[1:] & (x[1:] > 0)
    k2, c2 = np.unique((x[:-1] * BASE + x[1:])[m2], return_counts=True)
    m3 = ok[:-2] & ok[1:-1] & ok[2:] & (x[1:-1] > 0) & (x[2:] > 0)
    k3, c3 = np.unique(((x[:-2] * BASE + x[1:-1]) * BASE + x[2:])[m3], return_counts=True)
    b, t = c2 >= a.min_count, c3 >= a.min_count
    save(a.out, [names[i - 1] for i in order], count[order], (k2[b], c2[b]), (k3[t], c3[t]))
    if tr("en", "ar") == "ar":
        print(f"عدد الكلمات في النصوص {len(seq):,}، وفي القائمة {vocab:,}، والملف: {a.out}")
        return
    print(f"{len(seq):,} tokens, {vocab:,} words, {b.sum():,} pairs, {t.sum():,} triples -> {a.out} "
          f"({Path(a.out).stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
