# Translatio

Translatio takes a scholarly text from a PDF to a faithful Markdown master and on to a
translation into a language of your choice, stage by stage, in your browser.

It is built for the Digital Humanities: footnotes, the printed page numbers and quotations
in ancient languages are kept, not flattened. You bring a key for a language model
(Gemini, Anthropic, or anything that speaks the OpenAI interface, including local models
through Ollama or LM Studio), or none at all for the parts that need none.

Translatio is part of the Archilles family and uses
[Scriptor](https://github.com/kasssandr/archilles-scriptor) to read the PDF.

## How it works

A project goes through five stages. Within a stage you go as many rounds as you need;
only you close a stage, and you decide what comes next.

| Stage | Closed when |
|---|---|
| 1 Intake | the original, its languages and metadata are settled |
| 2 Master | the transcription in the original language is faithful and ready to translate |
| 3 Preparation | quotations in third languages and name forms are decided; the result is the source text the translation is made from |
| 4 Translation | the translation is complete and checked |
| 5 Production | the files you ordered (Markdown, PDF, EPUB, Word, InDesign) are made and delivered |

The names of the stages and of what production makes, in English and German, are in
[docs/GLOSSARY.md](docs/GLOSSARY.md).

In the master stage you see the page image on the left and the master on the right; both
scroll together. Findings of the checks (note numbering, page marks, open italics, stray
stamps) and your own notes sit in the text as underlines with a small bubble. A model can
read a page image and propose corrections; you accept or refuse each change. Every round
leaves a version; nothing is overwritten. The working copy is a plain Markdown file, so you
may also edit it in any other editor; Translatio takes such a change in as a version of
its own, after holding what you had typed here since the last version. A save refused
because the text changed meanwhile, in another window or by a run, is held as a version too.
Closing the tab or reloading right after typing loses nothing: the last edit goes out as the
page closes. Deleting a note or a bookmark asks first. When the text changed while an agent
worked on its draft, its work is kept as a proposal that no longer fits, showing what it
changed, to be carried over by hand.

The translation may also be made in the
[Archillator](https://github.com/kasssandr/archillator), which translates in the browser with
nothing to install. Both read the same source text and the same briefing: **Translate in the
Archillator…** in stage 4 gives you both files, and the translation made there comes back
into stage 4, where it is checked paragraph by paragraph as if it had been made here (note
references, page marks, note definitions, protected passages).

In the parallel view of stage 4 each paragraph can be translated anew on its own: by a model,
with a remark on what should be different, or by DeepL with your own API key (the free one
will do). DeepL gets the names decided in stage 3 as its glossary and the neighbouring
paragraphs as context, and it carries the note references and page marks back itself. A
translation made elsewhere can be pasted in; Translatio then puts the marks back.

A list of works cited and an index are not translated. Where Scriptor marks them as regions
(`[region: bibliography]`, `[region: index]`, each running to the next region mark), their
paragraphs are not sent to the model and stand in the translation, and in the parallel edition,
as printed. The note definitions at the end of the text are translated all the same. A region
Scriptor did not see can be marked by hand in stage 3.

Names and terms you decide in stage 3 can go into a **glossary** that outlives the project:
when you close the stage, Translatio offers what is new or changed, and a later project that
uses the glossary starts with those forms already set; the model then looks only for what is
new. In stage 4 a hint marks a paragraph where a decided form is missing. Glossaries are kept
in your settings, one per field if you like, and go in and out as CSV (also as a DeepL
glossary).

In production you order the translation on three axes: the reading or the study edition,
how a PDF is set (page for page with the original, running on, for a tablet, or beside the
original as a parallel text), and the files. Scriptor sets each of them; the colophon on the back
of the title page cites the original. The files go to `Documents/Translatio/Output`, or to
the folder you choose in the settings, under names that say what each is.

Not every project translates. Leave the target language empty, or give the original's, and
the translation stage drops out: production sets the master, for instance to turn an EPUB
into a PDF set the way you want it. Where the text should carry the enrichments of a study
edition (translations of Latin or Greek quotations, say), go through stage 3 first; its source
text is then what is set.

A Scriptor bundle comes in whole: drop its Markdown together with its `.pagination.json`
and the PDF of the edition, or add them in stage 1 later. With them, an original that is not
itself a PDF can still be set page for page, for a tablet or as a parallel text.

### From the terminal

Work that is easier in a terminal, alone or with an assistant, can begin and end in a
project, so that the project stays the one place a text is kept:

```
translatio new Essay.md --from it --to de        # a project; Essay.md.pagination.json beside it comes along
translatio new Essay.md --pdf Essay.pdf --read   # … and the master's first version at once
translatio new --calibre 4711 --from en --to de  # a project from a title of your Calibre library
translatio put essay-… translation Essay.de.md --close --tool "…" --models "…"
translatio show essay-…                          # stages, versions, folder
translatio note essay-… "Notes 12–14 still missing"  # the work note
translatio list
```

With `--calibre` the original is taken from the Calibre library of the settings, by the
title's id: a Scriptor master (Markdown) if it has one, with its pagination sidecar from the
title's `data/` folder and the title's PDF with the pages; else a PDF (it brings the page
images), else EPUB, DOCX, text or Kindle; `--format` names another. Title and author come from Calibre, and the project
names the title, so the colophon can cite it. The same is `POST /api/projects/calibre` for a
tool that drives the running Translatio, and `GET /api/calibre/{id}` says which formats a
title has.

`put` hands a text in to the master, the preparation or the translation as a new version;
with `--close` the stage is closed and the next on the project's way opens. A translation
handed in names the tool and models it was made with, as the colophon is to name them;
without them the colophon says it is a translation and claims no tool.

### Help by an agent

Where a text resists (a passage the OCR garbled, notes out of order, a chapter to make ready
for translation by an API, a paragraph no model gets right), the button in the top bar of
every stage (**✦ Claude**, **✦ Gemini**, **✦ Antigravity** or **✦ Codex**) opens a conversation
with a coding agent beside the editor: [Claude Code](https://claude.com/claude-code), the
[Gemini CLI](https://github.com/google-gemini/gemini-cli), the
[Antigravity CLI](https://antigravity.google/docs/cli/headless/) (`agy`) or
[Codex](https://github.com/openai/codex). It runs on your machine, in the project's folder,
under your own login with that agent: your subscription or quota, no API key of Translatio's.
The settings choose the agent for new conversations; a conversation stays with the agent it
began with. The selection in the editor can go along with your words, and the agent is told
the project, the stage, the open findings and notes. It reads what it needs itself: the pages
of the original, the versions, the decisions of stage 3. The folder's rules are written for it
in the file it reads them from (`CLAUDE.md`, `GEMINI.md`, `AGENTS.md`).

Google no longer serves the Gemini CLI on a personal Google login; it points people to its
Antigravity products instead. The Gemini CLI still runs on an API key from AI Studio (free
within limits) or on a Google Cloud project: by default Translatio hands it the Gemini key of
its own settings for each turn. On a Google subscription, the Antigravity CLI is the way: it
runs on the account's own quota.

The agent changes the stage's text in a draft, never the text itself. When it is done, what it
changed comes back as a proposal: all changes are selected, and you take them all or untick
the ones you do not want; what you take becomes a new version. A second turn of the
conversation goes on from the proposal not yet settled.

A conversation can be taken on in a terminal (**Terminal** in the panel opens the agent's own
session there, `claude --resume` and the like, in the project's folder) and back again: the
panel shows what was said there, and **Fetch changes** turns what the agent changed in the
draft into a proposal. The settings set, for each agent, how freely it may act (in its own
terms) and which model it uses.

Every turn draws on your subscription or quota, and a large task can draw a lot. So the agent
is told to ask before work beyond a short, bounded pass (rebuilding a text, going through a
whole book, scripts to reconstruct notes), with a rough estimate of the effort, and to start
only after a yes. Behind that rule stands a hard **limit per turn** where the agent has one:
Claude Code stops a turn at a set amount, reckoned at API prices (under a subscription a
measure of usage, not a bill; 5 dollars by default), the Gemini CLI after a set number of
model rounds (60 by default), the Antigravity CLI after a set time (20 minutes by default);
0 is no limit. Codex has none of its own. What was changed until
then is still offered as a proposal, and "go on" continues.

Two notes stand beside the text. The **colophon note** of an order goes into the colophon of
every file it makes, behind the citation of the original: a remark on this edition, such as an
older translation it gives for some passages, with its translator and title. The **work note**
of a project stands in no edition: it keeps the state of the work (what is missing, what is
still to do) for when you come back to it, and the list of projects shows its first line.

**Status:** under construction. This release holds all five stages; delivering the files to
Calibre or Zotero follows.

## Install and start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which also brings
Python. Then, on Windows, macOS or Linux:

```
uv tool install git+https://github.com/kasssandr/archilles-translatio
translatio
```

Translatio starts a small server on your own machine (only reachable from it) and opens
your browser. Projects are kept in `Documents/Translatio` unless you choose another folder
in the settings.

## Privacy

Your API keys stay in a settings file in your user folder, never in a project. When you
run a page correction, the page image and its text go to the provider you chose. With a
local model nothing leaves your machine.
Help by an agent runs the agent under your own login with it: what it reads in the project's
folder goes to its maker (Anthropic, Google, OpenAI), as in any session of that agent.

## Development

```
pip install -e ".[test,ui-test]"
python -m playwright install chromium webkit
python -m pytest
```

The interface needs no build step. The editor component (CodeMirror 6) is bundled once
into `src/translatio/web/vendor/codemirror.js`; `tools/cm-bundle` rebuilds it.

## License

MIT. Scriptor depends on PyMuPDF, which is licensed under the AGPL.
