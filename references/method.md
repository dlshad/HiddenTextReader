# How the scoring works

## The idea

1. The front print is masked out and the paper colour is subtracted. What remains is a faint dark trace.
2. Candidate wording is drawn with HarfBuzz and FreeType in several stand-in fonts at once. Their letter widths are adjusted to the front print, and the drawings are averaged and blurred to match the trace.
3. For each position on a line, the tool compares two explanations of the visible pixels: "this wording is printed here" and "this is blank paper". Covered pixels count for neither side.
4. A phrase is placed word by word with nearly even spacing. Its points are the sum over its words.

For a word template *t*, trace *g* and visible area *v*:

    points = (strength × Σ t·g − ½ × strength² × Σ t²·v) / noise

`strength` is how dark the hidden print is, in grey levels. `noise` is half the measured variance of random matches. Both are estimated by `lines` and stored in `case.json`. Doubling `noise` halves every score, so don't compare points between documents or after changing it.

## Why the controls matter

A long phrase placed freely always finds some position that fits a little. So `test` gives rivals the same freedom:

- the same words on every other hidden line
- about 20 ordinary sentences, cut to the same length, on the same line (on every line for `?:` rows)
- the same words in shuffled order

SUPPORTED needs at least 40 points, a lead of 40 over the best rival, and 1.8 times its score. These limits were set by hand during development, then checked on the practice pages below.

## Finding the lines on a page lit from the front

The trace is then a few grey levels deep, so `lines` works differently from a page held against light:

- The hidden sheet gets one plain turn, up to 8.5 degrees, instead of following bends.
- Leftover specks of front print count as strong noise at most.
- Rows are found by how dark they are as well as by their letters.
- Text on the back must fit 1.1 times better than text on a separate sheet. On our photos separate sheets reached 1.08.

## Where the hidden text starts and ends

`lines` compares the rows with the paper between them, column by column, in darkness and in roughness. The text starts and ends where that difference changes most. On 31 test photos the start came out within 40 pixels on 28. `read` starts each line there, give or take 80 pixels. `rank` doesn't depend on it.

## Ranking many phrases

`rank` compares hundreds of phrases with every line at once. For each phrase it takes the words that fit from its beginning on, anywhere on the side where reading starts, and asks how far their points stand above those of other phrases of the same width. The other phrases are the rest of your list and the sentences in `assets/control_sentences.txt`, so a long list also makes a better comparison. Among hundreds of wrong phrases the best one still leads by 3 to 5, so `rank` only suggests. `test` decides.

## Colours

`picture --reading` places every word of a finished reading with the rest of its row in the best place, after the words have settled the height of the row, up to 8 pixels either way. It then compares the word with the 20,000 most common words that are about as wide, in the same place. The lead is how many points it stands above the best of them. The colour comes from that lead and from the brackets. This is how often such words were right, on photos lit only from the front:

| Colour | Word | Readings the limits were set on | New readings |
|---|---|---|---|
| Green | no brackets, lead of -2 or more | 490 of 504 (97 %) | 149 of 154 (97 %) |
| Blue | no brackets, lower lead | 477 of 567 (84 %) | 160 of 187 (86 %) |
| Orange | brackets, lead of -4 or more | 338 of 482 (70 %) | 66 of 97 (68 %) |
| Red | brackets, lower lead | 325 of 620 (52 %) | 85 of 169 (50 %) |

The new readings are of mostly the same pages, and in both columns the rows stood at their true height. With rows found by `lines` expect less. In full readings of pages never used before, where the reader also found the rows (two pages with light behind, six without):

| Colour | Light behind the page | Lit only from the front |
|---|---|---|
| Green | 133 of 133 (100 %) | 50 of 62 (81 %) |
| Blue | 109 of 111 (98 %) | 35 of 57 (61 %) |
| Orange | 4 of 7 (57 %) | 55 of 122 (45 %) |
| Red | 10 of 20 (50 %) | 55 of 128 (43 %) |

Without light behind, the figures of the first table don't hold. 6 of the 12 wrong green words came from one English page. Both tables count list numbers as words; without them the last column reads 86, 64, 42 and 43 %, so there orange and red are worth the same. The lead alone can't replace the brackets: most words with a low lead are right too.

## Test results

Self-test pages have 10 hidden lines each. Every phrase was allowed to pick any line.

| Page | True lines confirmed | Possible |
|---|---|---|
| Arabic, exact font not available | 8 of 10 | 0 |
| Arabic, text on the back | 8 of 10 | 1 |
| Arabic, print half as dark | 6 of 10 | 2 |
| Arabic, photographed at an angle (earlier version) | 8 of 10 | 2 |
| English | 7 of 10 | 2 |
| Nothing hidden | 0 of 10 | 0 |

False confirmations: none in 768 tries on 36 phone photos of printed test pages, and none in 398 earlier tries. The earlier ones were real legal phrases that were not on the page, tried on three pages. Six came out as "possible, not proven", which is why that verdict should stay in brackets.

Lines that fail are mostly the shortest ones and those almost fully covered by front print.

The table was last run on Windows 11 with Python 3.14, the earlier tests on Linux with Python 3.13. macOS has not been tested. Persian, Kurdish and Turkish have not been tested.

## Settings worth knowing

| Where | Setting | Effect |
|---|---|---|
| `case.json` | `lines` | Baselines of the hidden lines. Edit freely. A few pixels matter. |
| `case.json` | `mirrored` | true when the text is on the back of the same sheet |
| `case.json` | `hidden_tilt` | Angle of the hidden sheet in degrees, already taken out of `page_level.png` |
| `case.json` | `ink_level` | Default 0.42. Lower it to mask more of the front print. Raise it to about 0.6 if a strong hidden trace is being masked as front print. |
| `case.json` | `language` | Word list file, or `none` |
| `lines` | `--keep-shape` | Don't level hidden lines that slope or bow against the front ones |
| `lines` | `--tilt` | Slope of the hidden lines in degrees, when the one found is wrong or missing |
| `lines` | `--threshold` | Default 0.3. Raise it if noise is being labelled as lines. |
| `read` | `--weight` | Default 2. Lower trusts the picture more, higher trusts language more. |
| `read` | `--vocab` | Default 30000 common words. Higher is slower. |

## Word statistics

`assets/words_ar.npz` holds 90,000 Arabic words with counts of common word pairs and triples, from about 40 million words of SANAD (CC BY 4.0) and Qatar-Legal-Arabic (CC BY-NC 4.0). The file is CC BY-NC 4.0. See `assets/LICENSE-DATA.md`. `scripts/build_words.py` builds a replacement from any text.

## Tried and left out

AraGPT2 (aubmindlab/aragpt2-base) was tested as the language guide instead of word counts. It read a clear line correctly, as the word counts do. On badly covered lines it wrote fluent nonsense. A stronger Arabic model could still help as a judge: export the top candidates from `read`, let the model rank them, then put the survivors through `test`. The picture should always have the last word.
