# Hidden text reader

To read text that shows faintly through a printed page, follow [SKILL.md](SKILL.md). It is the whole method.

To change the tool:

- `scripts/showthrough.py` holds all commands. `references/method.md` explains the scoring and the limits.
- Run `python scripts/selftest.py` (about three minutes) after any change to the scoring.
- Every message exists in English and Arabic: `tr("English", "العربية")`.
- The verdict limits in `judge` were checked against hundreds of false phrases. Don't loosen them to pass one page.
