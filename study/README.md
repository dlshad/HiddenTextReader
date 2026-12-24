# Study: the tool on real page photos

Four versions of the tool, compared on phone photos of printed pages whose hidden text is known.

![Six small charts comparing the four versions; the same numbers are in the tables below](chart.svg)

| Version | Commit | What it adds |
|---|---|---|
| Original | `60e0a5a` | the tool before this work |
| Round one | `0b5c094` | bug fixes, `look`, bent pages, `rank`, typical contract sentences |
| Round two | `e2eccd2` | the hidden sheet's own angle, the right side, where its text starts |
| Last version | `b305ecc` | quick search for one missing word, colours in the finished picture |

Later commits only change the wording about the colours.

## 1. The tool alone, 38 photos

Every photo was run with the true sentences and the rows they stand on handed over. The question is only: does `test` confirm what is really there, and refuse what is not? No Claude takes part, so the result is the same on every run. Photos on which the tool fails count as nothing confirmed. Per photo: [code-check.csv](code-check.csv).

| | Original | Round one | Round two | Last version |
|---|---|---|---|---|
| Photos on which the tool fails | 11 of 38 (29 %) | 0 | 0 | **0** |
| True sentences confirmed, light behind the page | 4 of 148 (3 %) | 57 (39 %) | 57 (39 %) | **57 (39 %)** |
| True sentences confirmed, page on the desk | 3 of 149 (2 %) | 8 (5 %) | 45 (30 %) | **45 (30 %)** |
| Unrelated sentences wrongly confirmed | 0 of 592 | 0 of 868 | 0 of 868 | **0 of 868** |
| Front-page sentences wrongly confirmed | 0 of 81 | 1 of 114 | 1 of 114 | **1 of 114** |

- Of the 11 failures, 5 were crashes, 5 enlarged the page without limit and 1 stopped with a message.
- Five desk photos were looked at while round two was built. On the 12 others the result is 0, 4, 27 and 27 of 106.
- The one wrong confirmation is on a photo with three sheets on top of each other. The limits in `judge` are unchanged.

## 2. Claude with the tool, 12 new photos

A fresh Claude (Opus 5.6) got one photo and one version of the tool, 40 minutes, and [this task](task.md). It knew nothing about the pages. One reading for each photo and version, 48 in all. None of these photos had been used for building the tool.

| | Original | Round one | Round two | Last version |
|---|---|---|---|---|
| **Words read right, of 1,690** | 441 (26.1 %) | 449 (26.6 %) | 475 (28.1 %) | **453 (26.8 %)** |
| Light behind, 3 photos, of 421 | 331 (79 %) | 351 (83 %) | 359 (85 %) | **368 (87 %)** |
| Desk, Arabic behind, 5 photos, of 699 | 71 (10 %) | 74 (11 %) | 72 (10 %) | **69 (10 %)** |
| Desk, English behind, 3 photos, of 570 | 39 (7 %) | 24 (4 %) | 44 (8 %) | **16 (3 %)** |
| **Invented words** (share of all words claimed) | 17 (3.7 %) | 7 (1.5 %) | 32 (6.3 %) | **36 (7.4 %)** |
| with Arabic behind, 8 photos | 15 | 7 | 8 | **14** |
| with English behind, 3 photos | 2 | 0 | 24 | **22** |
| Guesses in brackets that were right | 134 of 218 | 88 of 154 | 103 of 209 | **134 of 291** |
| Blank sheet behind, 1 photo | nothing invented | nothing invented | nothing invented | **nothing invented** |
| Typical time per photo | 27 min | 28 min | 21 min | **27 min** |

What this shows, by the [rules written before the test](rules.md):

- **Light behind: same or better.** 331 to 368 words, invented words unchanged at 2.
- **Desk: no gain.** 110 words before, 85 now, and more invented words.
- The differences over all photos are within luck (sign-flip test, original against last version: p = 0.84 for right words, 0.41 for invented words).
- Round one invents least. It was a real rival by our rule. The last version ships because it confirms 30 % of the true desk sentences instead of 5 %, and most of its extra invented words come from one English page.

## Limits

- One reading for each photo and version. The same tool, given the same four photos again, once read 69 words and once 146.
- Lit only from the front, under a tenth of the hidden words is read. A lamp or window behind the page changes that more than any version does.
- English behind the page is weak: there is no English word list, and a front in one script over a back in another needs settings by hand.
- All pages are 20 made-up contracts, one printer, one phone. `assets/phrases_ar.txt` was written without looking at them, but common contract wording overlaps: runs of 4 to 7 words with 8 of the 20 sheets, at most 18 % of a sheet's words. The original has no such list.
- Rounds one and two were read a few hours after the other two versions.
- One reading (round one, 021337) took 48 minutes on the clock because of a 15-minute stall. One (round two, 021754, the blank sheet) opened a log file of its own outside its folder. Both are kept.

## Repeat it

Score the 48 readings (plain Python, no packages):

```
python study/score.py
python study/score.py readings/last
```

Make a new reading: put one photo from `photos/` and a copy of the tool in an empty folder, give a fresh Claude the text in [task.md](task.md), save its answer as `readings/<name>/<photo>.txt` and score that folder.

Part 1 can't be repeated from this folder. Only 12 of its 38 photos are here, to keep the repo small, and its script is not included.

| File | What it holds |
|---|---|
| `photos/` | the 12 photos of part 2, exactly as the readers got them |
| `photos.json` | the sheet in front and the sheet behind for each photo, how it was lit, its checksum |
| `sheets.json` | the printed text of all 20 sheets |
| `readings/` | the 48 readings |
| `score.py` | the scoring |
| `code-check.csv` | part 1, photo by photo |

A word counts as right when it stands in the hidden text in the same order. Short words count only next to another match. Words in brackets are guesses and count neither as right nor as invented.

The sheets are made up; nobody's real contract is among them.
