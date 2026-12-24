---
name: showthrough-reader
description: Reads text from a second sheet, or from the back of the page, that shows faintly through a printed page in a photo or scan. Use it whenever someone asks what is hidden behind, under or on the other side of a printed document, mentions faint, ghost, bleed-through or show-through text, wants barely visible print in a photo of a letter, statement or form recovered, or wants somebody's claimed reading of such text checked. Built for Arabic print; other printed scripts work when wording can be guessed and then tested.
---

# Show-through reader

Normal text recognition fails on show-through because most letters are blurred or covered by the front print. This tool works the other way round: it draws candidate wording in a matching font, lays it over the trace, scores the fit, and checks that unrelated wording does not fit as well. Your job is to supply good candidates and to be strict about what counts as read.

## Before starting

**Look for a sharper copy.** Resolution matters more than any processing. If the picture came from social media, find the original post and use the largest version. Avoid copies with arrows or circles drawn on them. Ask the user for the original photo if they might have it. If they still have the page, ask for a photo with a lamp or a window right behind it: in our tests that let nearly the whole page be read, against a small part of it without.

**Install once per session:** `pip install -r requirements.txt` (add `--break-system-packages` if the system asks for it).

Messages are in Arabic by default. Set `SHOWTHROUGH_UI=en` (or add `--ui en` right after `showthrough.py`) for the English ones used in this guide.

Run commands from the skill folder. Keep one work folder per document, outside the skill folder, beside the photo for example, and give both by their full path: an update of the plugin replaces the skill folder. All positions are pixels in `work/page.png`.

## Workflow

### 1. Clean the photo

```bash
python scripts/showthrough.py clean photo.jpg --out work --direction rtl
```

If the page edges are not straight and parallel to the photo's edges, pass the page's corners, in pixels of the original photo, with `--corners x,y x,y x,y x,y` (top-left, top-right, bottom-right, bottom-left). Later steps fail on a page left at an angle. If a corner is hidden, cut off or bent, or the lower sheet sticks out, pick four points that frame the front text squarely instead, from its title down to its footer, and add `--room 15` to keep 15 % more on every side. Without it the page is cut at the four points. Give less room, or none, where a finger, the table or the edge of a sheet would come into the picture: `lines` takes them for text and can then name the wrong side. Check in `work/page.png` that the front lines run level and nothing printed is cut off. Use `--direction ltr` for Latin and other left-to-right scripts.

### 2. Read what the eye can read

```bash
python scripts/showthrough.py look work
```

Open every `look_N.png`: the trace is black, the front print light blue. If the black letters are mirrored, the text is on the back: add `--side back`. If the trace is grainy, compare with `--soft 2`. For a closer view use `--rows 900 1200 --zoom 3`, and `--cols 200 900` for part of the width. The green and purple numbers in the picture show these positions. They count along `work/page.png`, as in every other command, so with `--side back` the purple ones run from right to left.

Write down each hidden line you can read, top to bottom. A photo lit from behind can often be read almost completely this way, with names and numbers the tests below can't settle.

- Read letters, not sentences. A word is read when you can see most of its letters in the picture. A word you only expect there goes in brackets.
- A word partly under front print is also read, without brackets, when the letters you do see, its length and the words around it leave only one word it could be. This doesn't hold for names, numbers, dates and amounts: those need their own letters, because the sentence can't tell you which one it is. The numbers that count the items of a list are fine once you can read their neighbours.
- The eye decides for words it can see letter by letter. Such a word is read, without brackets, even if a later `test` is lukewarm about it.
- Go back to hard words with a closer view before giving up on them, and check every number digit by digit. `--plain` shows the same place without colouring the front print, which helps where hidden letters touch or run under it.
- Black specks with no letter shapes are paper grain. If that is all there is, nothing has been read. Trust the picture over `lines` and `read` here: they name lines and words on a blank sheet too, and on a thumb or a crease.
- Look at the photo itself too. Where the hidden sheet sticks out beside the front page, its letters can be read directly, but `clean` cuts them off. They give the starts or ends of the rows.
- Look at the foot of the page as well. A small footer often shows there. Check that it isn't the front page's own.
- Titles, signature lines and other short or larger text can only be read here, because the tests below need whole lines in the body size.

Steps 3 to 7 are for what the eye can't settle: smudged lines, words half under front print. If the eye has read the page, go straight to the report. If it shows rows of smudges, carry on.

### 3. Transcribe the front page

View `work/front_lines.png`, which labels each printed line F1, F2 and so on. Write `front.txt` with the exact printed words, one line each:

```
F3: the words of that printed line exactly as they appear
F4: the next one
```

The tool learns letter widths from this, so accuracy matters more than quantity. Use at least four or five full body lines. Leave out handwriting, titles in a different size, and lines you can't read with certainty. Short lines may have no F number, so match each number to its words in the picture.

### 4. Match the font

```bash
python scripts/showthrough.py fontfit work --text front.txt
```

Likeness above about 0.80 is good. Below 0.65, check the transcription and that no table shows at the sides of `work/page.png`, and start again from `clean`, then try other fonts with `--fonts file.ttf ...`. If it stays below, don't rely on `test`: it rejects correct wording.

This step may resize `work/page.png`. Positions you noted before it, margins included, no longer hold.

### 5. Find the hidden lines

```bash
python scripts/showthrough.py lines work
```

This reports whether the text is on a separate sheet or on the back, and labels lines L1, L2 and so on. The hidden sheet rarely lies exactly straight under the front one, so its lines are levelled first when that makes them sharper. The new picture is `work/page_level.png`, and `look` shows it too: look again, since rows of smudges can turn into words.

View `work/lines.png`. Real lines are evenly spaced. Remove labels that break the spacing or only sit on the edges of front print, and add missed lines, by editing `lines` in `work/case.json` (UTF-8). A few pixels matter, and everything below builds on these positions, so settle them first. Labels "guessed from the spacing" are usually short last lines of a paragraph. `margins` there says where the hidden text starts and ends, and `read` builds on it: correct it if the picture shows otherwise.

- If rows of smudges in `work/lines.png` still run at an angle to the orange lines, give the slope yourself, in degrees: `lines work --tilt 5.4` (plus or minus: the one that makes the rows level). A blank or creased lower part of the page can hide the slope, so leave it out with `--corners` in `clean`.
- If it warns that the trace shows no evenly spaced rows and `look` shows only grain, stop. Report that nothing can be read.
- If it names another side than the one you could read in `look`, your eye is right: run it again with `--side separate` or `--side back`.
- If it can't tell which way round the text is, it takes a separate sheet, which is far more common without light behind the page. Try your phrases with `--side separate` and with `--side back`.

### 6. Get candidate wording

Use several sources. They fail in different ways. Start these two in the background, and write your own sentences (below) while they run, three to four minutes together:

```bash
python scripts/showthrough.py rank work assets/phrases_ar.txt --top 3
python scripts/showthrough.py read work --line all
```

The first tries 1,100 bundled sentences from Arabic contracts, letters, notices and news, and often shows what kind of document it is. If every second line gives low points and no sense, those lines are the gaps between rows: take them out of `case.json`.

On a page lit only from the front, finding the wording is the hard part: the right words nearly always win in `test` once you try them, unless the line runs under front print.

- **Your knowledge of the document type, in bulk.** Write 200 to 300 whole sentences that documents of a few likely kinds would contain, one per line without line names, and run `python scripts/showthrough.py rank work mine.txt`. In well under a minute it lists, for every line, the phrases that fit best for their width. Most lists show nonsense: look for the same subject coming up on several lines, and for leads above 3 with four or more words. Then write 50 to 100 new sentences on that subject, in different wordings for each line, and rank again. Keep going until nothing new turns up. This is the most productive source on photos lit from the front. If two rounds bring no subject that repeats and `test` supports none of it, the trace is too weak: stop and report that nothing can be read.
- **Automatic reading**, two to four minutes for a whole page. Most of it is wrong. Look for two or three neighbouring words that make sense for this kind of document, and for the same subject turning up on several lines. Of the "clearest single words" with 20 points or more, about one in five is right. Put these leads in phrases and test them.
- **Automatic reading again, with your own sentences:** add `--phrases mine.txt`. This helps most on lines nobody has guessed. `--before "words"` carries on from words already read at the start of a line.
- **Single gaps:** `python scripts/showthrough.py words work --line L4 --right 900 --left 810 --before "..." --after "..."`

Then grow a phrase that works, one word at a time in both directions. A correct word usually adds 10 points or more. If the total falls, the word is wrong or hidden. Once one line is read you know what the document is about: write new phrases for the lines around it.

Don't settle on a subject because of one line. Until two or three lines are SUPPORTED and agree, keep other kinds of document in play.

Know when to stop. On a page lit from behind the eye gets nearly everything: one closer look at each gap and one round of `test` are enough. On other pages, go on while each round adds words, and stop after two rounds that add none.

### 7. Test every wording the eye couldn't settle

```
L4: a phrase on a known line
L4 right=1220-1244: a phrase that must start at the margin
?: a phrase that may be anywhere
```

Name the line as soon as you know it. A `?` phrase has to beat every rival on every line of the page, so true wording often stops at "possible" there and passes on its own line.

```bash
python scripts/showthrough.py test work phrases.txt
```

| Verdict | Meaning | How to report it |
|---|---|---|
| SUPPORTED | Fits far better than the same words elsewhere and than unrelated sentences | As read |
| words fit, order unclear | Shuffled words score nearly as well | As read, with the order flagged |
| possible, not proven | Better than its rivals, but not clearly | As a possibility, in brackets |
| NOT supported | No better than chance | Leave it out |

Points are a relative score, not a percentage. Words printed in `[ ]` have little visible support of their own, even inside a supported phrase. The line under each verdict gives the phrase's place on the page and the points of every word. A `-` for unrelated sentences means the phrase had already failed against another line.

"Possible, not proven" covers the whole phrase, so the whole phrase goes in brackets, however well one of its words fits your idea of the document.

SUPPORTED is about the phrase as a whole. Strong words carry weak ones along, at the start of a line too, so before you report a phrase, test it again with each doubtful word swapped for one of the same length that would also make sense there: another verb ending, another number, name or month. If a rival comes within about 4 points, or 10 on a page lit only from the front, `test` can't decide between them. Compare them by eye with `python scripts/showthrough.py picture work`, which draws the tested words right under the trace. If you can't tell either, put the word in brackets. When such a change turns out better for a word that comes back on other rows, like the name of a party, try it on those rows too. Numbers, dates and weekdays nearly always end that way unless the eye can read them. On a page lit only from the front this matters most: in measurements, even inside a correct sentence, some other word fitted the ink as well as the right one half of the time. So write there without brackets only words that the rest of the phrase forces ("the first party" against "the second party" is not forced), and bracket every word you picked from several that made sense. The more versions you have tried, the larger the lead you should ask for. After hundreds, one SUPPORTED line that no other line agrees with is a guess, and it goes in brackets.

### 8. Show the evidence

`python scripts/showthrough.py picture work` draws each trace with the matching wording underneath. Offer it to the user so they can judge for themselves.

For the whole page, write the finished reading to a file, one row per hidden line with the brackets in place, and draw it with a coloured line under every word (about half a minute):

```
L4: the words you read [a guess] and more words
L5: [unreadable] some words [unreadable]
```

```bash
python scripts/showthrough.py picture work --reading reading.txt
```

Green is the surest and blue less sure; both stand without brackets. Orange and red are the bracketed guesses, red the weak ones, and grey was not read. On new pages with light behind, nearly every green and blue word was right. Lit only from the front, about four of five green words were right and three of five blue ones, so tell the user which kind of photo it is. The colours build on your brackets, so they are only as honest as those: never take brackets off to turn a word green. In the text itself the brackets stay, because colours are lost when it is copied.

## Reporting

Someone may quote the result as fact, so the text itself has to show what is solid.

- Put every word that is neither read letter by letter in the `look` pictures nor supported by `test` in brackets inside the text. Mark unreadable stretches as `[unreadable]`. A note underneath isn't enough, because text gets copied without its notes.
- `read` produces fluent sentences even where nothing is legible. Never present its output, or your own filler, as recovered text.
- If the user asks for a complete version of what it might say, keep your additions in brackets. If it is for publication, advise leaving the gaps marked instead.
- Say where a clue came from if someone else supplied it.
- Call it a technical reading of a photo, not a forensic examination. It can't show who wrote the page or whether it was signed.
- Hidden text can expose people. If the contents could put someone at risk, such as a source, a witness or a patient, say so before it gets published. Don't use this to dig out a private person's address, ID numbers or medical details.

## Limits

- Handwriting doesn't work, because the letter shapes aren't predictable.
- Very short phrases of one or two words rarely reach SUPPORTED. Test them as part of a longer phrase.
- Lines almost fully covered by front print stay unreadable. Report them that way.
- If the hidden page uses a different font from the front, pass likely fonts to `fontfit` and compare the scores of a phrase you are confident about, such as a standard heading.

For another language, `clean`, `fontfit`, `lines`, `rank`, `test` and `picture` work as they are, given a font with the right letters. `read`, `words` and `picture --reading` need a word list: see `scripts/build_words.py`. Set `"language": "none"` in `case.json` for Persian, Kurdish or Urdu until you have one, because the bundled list is Arabic.

`python scripts/selftest.py` checks the installation in about three minutes. `scripts/make_example.py` makes a practice page with known hidden text. `references/method.md` explains the scoring, the settings and the test results. Read it before changing any numbers.
