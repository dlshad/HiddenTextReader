# words_ar.npz

Arabic word, word-pair and word-triple counts. Licensed under [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/): share and adapt with credit, not for commercial use. The MIT License in the main folder does not cover this file.

Derived from:

- **SANAD: Single-Label Arabic News Articles Dataset for Automatic Text Categorization** (version 2), Omar Einea, Ashraf Elnagar, Ridhwan Al-Debsi, 2019. https://doi.org/10.17632/57zpx667y9.2 , CC BY 4.0. Read through the copy at https://huggingface.co/datasets/arbml/SANAD
- **Qatar-Legal-Arabic**, ymoslem. https://huggingface.co/datasets/ymoslem/Qatar-Legal-Arabic , CC BY-NC 4.0

Changes made: vowel marks were removed, words and word sequences were counted (legal text counts four times), large counts were rounded, and rare sequences were dropped. The file contains no articles or sentences.
