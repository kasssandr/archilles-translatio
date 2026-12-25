# Glossary

Every term of Translatio is fixed twice: in English, the language of this repository and of the
interface, and in German. The code column is what files, settings and code use; it never
changes with the language. A further interface language adds a column here and a block in
`src/translatio/web/i18n.js`.

The terms Translatio shares with the other tools of the family (*original*, *master*,
*source text*, *enrichments*, *reading edition*, *study edition*) are defined in the
family's [glossary](https://github.com/kasssandr/archilles/blob/main/docs/GLOSSARY.md). This
one holds Translatio's own.

## Stages

| Code | English | Deutsch | Closed when |
|---|---|---|---|
| `intake` | Intake | Eingang | the original, its languages and metadata are settled |
| `master` | Master | Master | the transcription in the original language is faithful and ready to translate |
| `preparation` | Preparation | Vorbereitung | quotations in third languages and name forms are decided |
| `translation` | Translation | Übersetzung | the translation is complete and checked |
| `production` | Production | Herstellung | the files ordered are made and delivered |

What stage 3 makes is the source text, *Ausgangstext*: the master made ready for translation.
Its tab *Passages and names*, *Passagen und Namen*, is where the treatment of quotations in
third languages and of names is decided. Stage 5 takes its name from publishing, where
production, *Herstellung*, is the work of setting, printing and binding a book.

Until December 2026 stage 3 was called *Template*, *Vorlage*, and stage 5 *Output*,
*Ausgabe*; a project kept its original as `source`. Translatio moves a project of that time
on when it opens it.

### Without translation

A project translates when its target language is given and is not the original's
(`Project.translates`). One that does not takes a shorter way: from the master, or from the
source text where its stage is closed, to production; the translation stage is *not needed*,
*entfällt* (shown, never stored, as `skipped`). Production then sets the source text, without
its protection marks, where it carries the enrichments of a study edition, and the master
otherwise. The colophon cites the original and says nothing of a translation.

### Bundle

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `pages_pdf` | PDF with the pages | PDF mit den Seiten | for an original without pages (Markdown, EPUB …), the PDF of the edition its page marks follow; kept beside it in `original/` |
| `pagination` | pagination | Paginierung | the bundle's `….pagination.json`, which says which page of that PDF carries which page mark; kept as `master/pagination.json` |

A Scriptor bundle is a master with its pagination sidecar and the PDF it was made from. Read
in whole, at the intake or added there later, it keeps what page for page, tablet and
parallel text need.

### Corrections for the master

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `upstream` | corrections from the source text | Korrekturen aus dem Ausgangstext | what was changed by hand in the source text and belongs in the master too, offered for it as a proposal |
| `kept` | in the source text only | nur im Ausgangstext | such a change the person left out: not offered again until that place is changed once more; kept in `preparation/upstream.json` |

Much of what wants correcting in the master is seen only in a later stage, and corrected
there. The source text is the master made ready line for line; what stage 3 adds to it
(protection marks, citations linked to their entries, translations beside passages in a
third language) is taken out before the two are compared, so that only the hand changes
remain. The master's number in the stage bar says how many wait, and closing stage 3 or 4
mentions them. A master changed after the source text was made from it has *moved* only
where it holds a change the source text lacks: what it took in from the source text is no
news to it.

## Version

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `v001` … | version | Fassung | one state of a stage's text, never overwritten: what a run made, what was changed by hand or outside Translatio |

*Fassung* is used here as textual scholarship uses it, for a state of a text. It names no
edition.

## Colophon

Every setting's colophon cites the original: *Cite by the original*, *Zitiert wird nach dem
Original*. It does so from what the intake knows of it: author, title, year, and where it
appeared, *published in*, *Erschienen in* (code `published_in`): a journal or a collection
with volume, year and pages, or for a book place and publisher. Behind the citation it says
that the text is a translation, from which language, and that it was made with the help of
AI: *Übersetzung aus dem Englischen, KI-gestützt (Translatio, …)*, *Translated from English,
with the help of AI (Translatio, …)*.

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `colophon_note` | colophon note | Vermerk im Kolophon | what the order adds to every file's colophon, behind the citation: a note on this edition, such as an older translation it gives beside the new one, with translator and title (Scriptor: `--colophon-note`) |

*Vermerk* is the word of the book trade for such a line in the imprint. The colophon note
belongs to the order, not to the text: the Markdown and the project's versions do not carry
it.

## Work note

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `work_note` | work note | Arbeitsnotiz | what the person notes of the state of a project, for coming back to it after months: what is missing, what is still to do, why it is not done. It stands in no edition |

The work note is kept in `project.json` with the date of its last change, opened from the top
bar of every stage, shown in the list of projects and by `translatio note`, `show` and `list`.
It is not one of the notes in the text (`notes.json`), which are anchored to a place and belong
to a stage.

## Footnotes at the paragraph

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `notesInline` | footnotes at the paragraph | Noten am Absatz | a way of showing a stage's text in the editor: each footnote below the paragraph that refers to it, edited there by a click, its definition at the end dimmed meanwhile |

A footnote is defined at the text's end, far from its reference, as Pandoc wants it; whether
it belongs to its sentence is read with both together. Over a reference its note shows, and
Ctrl+click goes from a reference to its note and from a note's number back to its first
reference. The interface says *Footnotes*, *Noten*: in English *notes* are the person's
notes on the text (`notes.json`), in German *Anmerkungen*.

## Help by an agent

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `assist` | help by an agent | Hilfe durch einen Agenten | an agent called from the panel beside a stage: on this machine, in the project's folder, under the person's own login with it |
| `agent` | agent | Agent | the program that helps: `claude` (Claude Code), `gemini` (Gemini CLI), `antigravity` (Antigravity CLI, `agy`), `codex` (Codex CLI); one adapter each in `agents.py` |
| `session` | conversation | Gespräch | one of the agent's sessions, kept by the agent; it stays with the agent it began with and can be taken on in a terminal and back |
| `draft` | draft | Entwurf | the copy of a stage's text the agent changes (`assist/draft-<stage>.md`); the text itself is changed only through a proposal |
| `proposal` | proposal | Vorschlag | a changed text offered for a stage, change by change; what the person accepts becomes a version. The page correction makes them too |
| `max_budget_usd`, `max_turns`, `max_minutes` | limit per turn | Grenze je Durchgang | where the agent stops a turn: Claude Code at a cost reckoned at API prices, the Gemini CLI after a number of model rounds, the Antigravity CLI after a time |

## Production

An order, *Auftrag*, is one choice or more on each of three axes: which text, how it is set,
and in which file. Stage 5 makes every combination, and each file's name says which it is:
`Breier - Wenn du nicht der König bist (Leseausgabe, Neuumbruch).pdf`. Where the text
carries no enrichments, the reading and the study edition are one text, made once, and the
name leaves the edition out.

### Text

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `reading` | reading edition | Leseausgabe | the text without its enrichments |
| `study` | study edition | Studienausgabe | the text with its enrichments |

The pair is the one publishers draw between a reading edition and a study edition. A
*Fassung* is a version (above), never one of these two.

### Setting

| Code | English | Deutsch | Meaning | Scriptor |
|---|---|---|---|---|
| `page_for_page` | page for page | seitengetreu | one page for every page of the original, with its page numbers; where one is not enough, 50a, 50b | `typeset` |
| `reflow` | reflow | Neuumbruch | broken anew into lines and pages; where a page of the original begins, its number stands in the margin or in the text | `typeset --flow --marks margin` or `inline` |
| `tablet` | tablet | Tablet | each page of the original on two pages side by side, a on the left, b on the right, for a tablet held sideways or a screen | `typeset --profile tablet` |
| `parallel` | parallel text | Synopse | the original's page on the left, the same page translated on the right | `typeset --profile parallel --original` |

*Page for page* is the term of reprinting: a text set anew page for page keeps the pages of
the edition it follows. *Reflow* is a term of typesetting and of e-books: the text is freed
from the lines and pages it was printed in and runs on as the width of the page and the size
of the type demand; its opposite is a fixed layout. Scriptor reflows the original once
already, when it makes the master (`scriptor reflow`). *Parallel text* is the English term for
an original and its translation on facing pages; *synopsis* would read as a summary in
English, and *Synopse* is the German term for the same arrangement.

Page for page, tablet and parallel text keep the original's pages, so they need an original
with pages: a PDF. Until December 2026 *page for page* was called *reference*, *Referenz*,
and *parallel text* *synopsis*; an order saved then is read with the present names.

A parallel-text page that needs more room than the original's has two forms (Scriptor:
`--overrun`):

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `extended` | extended page | verlängerte Seite | the translation's page runs as long as it needs |
| `extra` | extra page | Zusatzseite | the translation's page has the original's size and runs on to a further page, 50a and 50b, and the original's page stands beside it again |

The view of stage 4 that sets the source text beside the translation, paragraph by
paragraph, is the *parallel view*, *Synopse*; where it must be told apart from the setting,
the second is the *parallel text (PDF)*, *Synopse (PDF)*. A paragraph of the source text
can be corrected there, where its slip is seen (`correct_source`): the correction goes into
the source text, the run takes it without asking for a new translation, and it is offered
for the master like any other correction from the source text.

Where the translation joins paragraphs into the lines of one, or splits one into several,
by line breaks (a backslash at a line's end: verses, a note of several paragraphs), the two
no longer pair. The *structure from the translation*, *Struktur aus der Übersetzung*
(`structure`), finds such places by the number of lines between the marks both texts share,
and takes them into the source text and the run on the person's word; from there they are
offered for the master. A paragraph of prose split or joined without a line break cannot be
told so: its place is named, to be aligned by hand.

A held version of stage 4 shown in a third column beside the working copy, for reading
and for taking over a paragraph, is the *comparison version*, *Vergleichsfassung*
(`compare`, `cmp*` in code and CSS). It is chosen from the stage's versions, one at a time.

### Design

How a PDF is set, beside which text and which setting (Scriptor: `--design`, `--font`,
`--paper`). *Ausstattung* is the publisher's word for a book's typographic dress.

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `design` | design | Ausstattung | the dress of the PDF |
| `ornamented` | ornamented | Schmuck | as a book is set: centred heads in spaced small capitals, a chapter's opening words in small capitals, a vignette at the end, a title between fine rules |
| `plain` | plain | Sachlich | as a journal sets an essay: heads flush left in semibold, the page number at the outer edge, nothing added |
| `auto` | as the text asks | nach dem Text | an essay (one chapter at most) plain, a book ornamented, unless the settings say otherwise |

*Ornate* would say too much: overladen. The typeface, *Schrift* (`font`), is EB Garamond
(`garamond`), Libertinus Serif (`libertinus`), Noto Serif (`noto`) or Gentium Book Plus
(`gentium`); by default Garamond when ornamented and Noto Serif when plain. A reflowed PDF
has a paper, *Format* (`paper`):

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `octavo` | octavo | Oktav | 150 × 225 mm, the scholarly book |
| `a5` | A5 | A5 | 148 × 210 mm, printed as a booklet on A4 |
| `a4` | A4 working copy | A4-Arbeitsexemplar | a line of some seventy characters, the rest a wide outer margin for notes by hand |
| `letter` | Letter working copy | Letter-Arbeitsexemplar | the same on US Letter |

The settings that keep the original's pages keep their size too. A file's name says the paper
where it is not octavo: `… (Neuumbruch, A4-Arbeitsexemplar).pdf`.

### File

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `md` | Markdown | Markdown | the master and the translation as Translatio keeps and archives them |
| `pdf` | PDF | PDF | in one of the settings above |
| `epub` | EPUB | EPUB | runs on; the original's pages in its page list, the notes as pop-ups (`scriptor epub`) |
| `docx` | Word | Word | runs on, with real footnotes and the original's pages as bookmarks; for further editing (`scriptor docx`) |
| `idml` | InDesign (IDML) | InDesign (IDML) | the reflowed setting as a layout document, in its paper, design and face, the face beside it in `Document Fonts`; for further work in InDesign or DesignCraft, which sets it (`scriptor idml`) |

### Output folder

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `output_dir` | output folder | Zielordner | where production delivers the files it makes; unless chosen in the settings, `Output` in the projects folder |

Since stage 5 is *production*, *output* names no stage, only this folder. The German keeps
*Ausgabe* for the editions, so the folder is the *Zielordner*.

## Enrichments

How a setting treats the enrichments (Scriptor: `--enrichments`):

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `none` | none | keine | left out: the reading edition |
| `notes` | lettered notes | Buchstabennoten | a series of notes of their own, a, b, c through the volume and from a again after z; at the foot of the page in a PDF, a pop-up in an EPUB. One of up to four words, and one that is a line of its own, stays in the text |
| `inline` | in the text | im Text | in brackets where they stand |

Each enrichment stands in brackets behind the place it concerns, opened by a label and a
colon: `[Transl.: …]`, `[1912: …]`, `[Engl. Ausg.: …]`. A translation's label is known; the
labels of the others are declared in the document's metadata block
(`enrichments: Engl. Ausg.; 1912`), since an author sets brackets too. Scriptor's format
specification, §4.9, states the convention.
