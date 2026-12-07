# Glossary

Every term of Translatio is fixed twice: in English, the language of this repository and of the
interface, and in German. The code column is what files, settings and code use; it never
changes with the language. A further interface language adds a column here and a block in
`src/translatio/web/i18n.js`.

## Stages

| Code | English | Deutsch | Closed when |
|---|---|---|---|
| `intake` | Intake | Eingang | the original, its languages and metadata are settled |
| `master` | Master | Master | the transcription in the original language is faithful and ready to translate |
| `preparation` | Preparation | Vorbereitung | quotations in third languages and name forms are decided |
| `translation` | Translation | Übersetzung | the translation is complete and checked |
| `output` | Output | Ausgabe | the outputs ordered are made and delivered |

What stage 3 makes is the *source text*, *Ausgangstext*: the master made ready for translation,
what a translator must leave alone protected, quotations in third languages and the forms of
names decided. The translation is made from it. Its tab *Passages and names*, *Passagen und
Namen*, is where those decisions are taken. Until December 2026 stage 3 was called *Template*,
*Vorlage*; Translatio moves a project of that time on when it opens it.

## Original

The printed text a master is made from is the *original*, *das Original* (code: `source`). Its
pages and its note numbers are what a reader cites, and every setting's colophon says so: *Cite
by the original*, *Zitiert wird nach dem Original*. Not *Vorlage*, which in German means the
printed original as often as a template.

The colophon cites the original from what the intake knows of it: author, title, year, and
where it appeared, *published in*, *Erschienen in* (code `published_in`): a journal or a
collection with volume, year and pages, or for a book place and publisher. Behind the
citation it says that the text is a translation, from which language, and that it was made
with the help of AI: *Übersetzung aus dem Englischen, KI-gestützt (Translatio, …)*,
*Translated from English, with the help of AI (Translatio, …)*.

## Outputs

An output is one choice on each of three axes: which text, how it is set, and in which file.
An order of stage 5 may choose several on each; it makes every combination, and each file's
name says which it is: `Breier - Wenn du nicht der König bist (Lesefassung, Fließsatz).pdf`.
Where the text carries no enrichments, the reading and the study version are one text, made
once, and the name leaves the version out.
The *reading version, reflow* is a clean PDF that runs on with the original's page numbers as
marks. The *study version, reference* is a PDF page for page with the enrichments as lettered
notes.

### Text

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `reading` | reading version | Lesefassung | the text without its enrichments |
| `study` | study version | Studienfassung | the text with its enrichments |

The pair follows the distinction publishers draw between a reading edition and a study
edition, *Leseausgabe* and *Studienausgabe*.

### Setting

| Code | English | Deutsch | Meaning | Scriptor |
|---|---|---|---|---|
| `reference` | reference | Referenz | one page for every page of the original, with its page numbers; where one is not enough, 50a, 50b | `typeset` |
| `reflow` | reflow | Fließsatz | broken anew into lines and pages; where a page of the original begins, its number stands in the margin or in the text | `typeset --flow --marks margin` or `inline` |
| `tablet` | tablet | Tablet | each page of the original on two pages side by side, a on the left, b on the right, for a tablet held sideways or a screen | `typeset --profile tablet` |
| `synopsis` | synopsis | Synopse | the original's page on the left, the same page translated on the right | `typeset --profile synopse --original` |

*Reflow* is a term of typesetting: the text is freed from the lines and pages it was printed in
and runs on as the width of the page and the size of the type demand. Its opposite is a fixed
layout. Scriptor reflows the original once already, when it makes the master (`scriptor reflow`).

Reference, tablet and synopsis keep the original's pages, so they need an original with pages: a
PDF.

A synopsis page that needs more room than the original's has two forms (Scriptor:
`--overrun`):

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `extended` | extended page | verlängerte Seite | the translation's page runs as long as it needs |
| `extra` | extra page | Zusatzseite | the translation's page has the original's size and runs on to a further page, 50a and 50b, and the original's page stands beside it again |

The synopsis view in stage 4 and the synopsis as an output share the name; where they must be
told apart, the second is the *synopsis (PDF)*, *Synopse (PDF)*.

### File

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `md` | Markdown | Markdown | the master and the translation as Translatio keeps and archives them |
| `pdf` | PDF | PDF | in one of the settings above |
| `epub` | EPUB | EPUB | runs on; the original's pages in its page list, the notes as pop-ups (`scriptor epub`) |
| `docx` | Word | Word | runs on, with real footnotes and the original's pages as bookmarks; for further editing (`scriptor docx`) |

## Enrichments

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `enrichments` | enrichments | Anreicherungen | what is added to the text beyond what its author wrote: translations of passages in third languages, corrigenda, addenda |

Each stands in brackets behind the place it concerns, opened by a label and a colon:
`[Transl.: …]`, `[1912: …]`, `[Engl. Ausg.: …]`. A translation's label is known; the labels of
the others are declared in the document's metadata block (`enrichments: Engl. Ausg.; 1912`),
since an author sets brackets too. Scriptor's format specification, §4.9, states the convention.

How a setting treats them (Scriptor: `--enrichments`):

| Code | English | Deutsch | Meaning |
|---|---|---|---|
| `none` | none | keine | left out: the reading version |
| `notes` | lettered notes | Buchstabennoten | a series of notes of their own, a, b, c through the volume and from a again after z; at the foot of the page in a PDF, a pop-up in an EPUB. One of up to four words, and one that is a line of its own, stays in the text |
| `inline` | in the text | im Text | in brackets where they stand |
