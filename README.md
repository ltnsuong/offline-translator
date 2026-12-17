# Offline Translator (VI · EN · RU)

A private translation workbench for your Mac. It reads Word, Excel, PDF and **scanned** documents,
translates between Vietnamese, English and Russian with a model that runs **on this Mac**, keeps the
original layout, and learns from every translation you approve (translation memory + glossary, like Trados).

Nothing is sent to the internet: the app listens only on `127.0.0.1`, and the model server (Ollama)
runs locally. The app refuses to talk to any model server that is not on this computer.

## Install (once, with internet)

1. Install **Ollama** for Mac from https://ollama.com/download and open it once.
2. Install **Homebrew** if you don't have it (https://brew.sh). It is used to install the OCR engine.
3. In Terminal:
   ```bash
   cd ~/path/to/OfflineTranslator
   chmod +x install.sh && ./install.sh
   ```
   This creates a Python environment, installs Tesseract OCR with Vietnamese and Russian, and
   downloads the translation model (`translategemma:12b` on 16 GB+ RAM, `translategemma:4b` on 8 GB).

After this you can disconnect from the internet. Everything below works offline.

## Use

Open **Offline Translator** from Launchpad or Spotlight (the installer puts the app in `~/Applications`;
drag it to the Dock to keep it there). It opens in its own window. `Offline Translator.command` does the same.

**Your work is always saved.** Every translated or edited segment is written to disk immediately.
If you close the app or the Mac shuts down in the middle of a document, the next time you open the app
it carries on from where it stopped. Nothing is lost.

| What | Where |
| --- | --- |
| Memory, glossary, documents in progress, settings | `~/Library/Application Support/OfflineTranslator` |
| Exported translations (copied automatically) | `~/Documents/Offline Translator/<document> (EN-VI)/` |

Keep the program folder (this folder) where it is; the app runs from it. Updating the program never touches your data.

1. **Documents** – choose a file, the languages, and press *Start*.
   Scanned PDFs and photos (PNG, JPG, TIFF) are detected and read with OCR automatically;
   tick *Force OCR* if a PDF is a scan that already has a bad text layer.
2. **Review** – source and translation side by side.
   - Edit the translation; changes save when you leave the box.
   - **⌘+Enter** approves the segment and jumps to the next one. Approved segments go into the memory.
   - **TM** shows similar past translations and glossary terms; click one to use it.
   - **↻** asks the model again for that segment.
   - ⚠ warnings come from automatic checks: missing numbers, glossary not followed, broken formatting, untranslated text.
3. **Export translated file** – downloads the document in the original format and layout:
   - `.docx` → `.docx` with the same fonts, bold/italic, tables, headers and footers
   - `.xlsx` → `.xlsx` with formulas and formatting untouched
   - digital `.pdf` → `.pdf` with the translation in the same boxes
   - scans / images → a `.pdf` that looks like the scan, plus an **editable `.docx`**

## Reading Vietnamese scans well

Three things make the biggest difference (measured on Vietnamese test scans):

1. **High-accuracy OCR models.** Run `./update_ocr_models.sh` once, with internet. *Settings → Reading scans* shows
   whether they are installed. On a fax-quality scan, accented words read correctly went from 35% to 88%.
2. **Automatic image clean-up.** Before reading, the app evens out the lighting (so shaded scans and phone photos
   work) and turns faxes into clean black and white. Nothing to set.
3. **"OCR unsure" warnings.** Segments the OCR is not sure about are marked, and doubtful words are highlighted in
   yellow. Choose *Show → OCR unsure* to check them first against *view original*. Fix them with **✎ Edit source**
   before translating, because a wrong source word gives a wrong translation.

4. **Automatic accent correction.** Tesseract often reads the right letters with the wrong accent, mostly in
   capitals (TỎNG GIÁM ĐÓC, VĂN ĐÈ) and sometimes in normal text (tiền hành, Hội đông). The app checks every line
   against a built-in dictionary of 74,000 Vietnamese words, a list of frequent official-letter phrases
   (`otranslate/data/vi_official.txt`, add your own) and your glossary, and fixes the accents when exactly one
   word fits. Only accents change, never letters; names are never touched. Each correction is shown **in green**
   in Review; hover to see what the scan read. Turn it off in *Settings → Reading scans*.
5. **Lists and forms.** Numbered lines keep their numbers, each item is its own segment, and
   "name ………… role" rows stay together in order (in Word they come out on one line with a tab).
   Handwritten numbers and dates cannot be read; they are left out of the Word file (fix them in Review with
   ✎ Edit source if you need them).

Scan at 300 dpi when you can. A clean scan still beats any clean-up.

## Scans keep their layout

For a scanned PDF or a photo, the app now reads the page layout as well as the words, and you get **two files**:

- **`…_EN.docx` – an editable Word document rebuilt like the original:** same page size and margins,
  centred / right / justified text, bold headings, font sizes, the spacing between blocks, side-by-side columns
  (e.g. the two-column letterhead of an official letter), ruled tables with every cell in place, and stamps or
  coloured seals copied as pictures. This is usually the file to send.
- **`…_EN.pdf` – the original scan with the translation written over it**, in the same places and alignment.
  Good for checking that nothing is missing.

Tips: scan at 300 dpi, straight and in colour (colour lets the app keep red/blue stamps). Phone photos work too;
they are turned upright and treated as A4. Check tables and signature blocks in Word: the layout is rebuilt, not
copied, so an unusual form may need a small touch-up.

## Reading scans with an AI vision model (most accurate)

Tesseract reads letter by letter and often gets Vietnamese accents wrong. A *vision model* looks at the text the way a
person does - the same idea as Claude reading a scan, but small enough to run on your computer in Ollama, with nothing
sent anywhere.

The app keeps its own layout detection (columns, tables, stamps, alignment) and asks the vision model to read the text
of each block. Each answer is checked against what is on the page; if the model misreads or invents text, the app keeps
the normal reading and marks the block for checking. If Ollama or the model is not available, the app simply uses
Tesseract.

1. Install a vision model once (with internet; on a work computer only with IT's approval):
   `ollama pull qwen3-vl:4b`  (or `qwen3-vl:8b` on a strong computer, or `gemma3:4b`)
2. Settings → Reading scans → Engine: *Automatic* uses it as soon as it is installed (or choose *AI vision model*).
3. Delete and re-add a scan to read it again.

It is slower than Tesseract (roughly a minute or more per page, depending on the computer); the queue shows progress
block by block. The translation model (TranslateGemma) is never used for reading: it would translate instead of copy.

## Editing the translation as a Word document

With **View -> Original + segments + translation**, the right-hand side shows the translation as a **Word page you can
edit** (choose "Word (editable)" at the top of that side; "PDF preview" is still there). The toolbar has the usual
Word tools: undo/redo, font, size, bold, italic, underline, strikethrough, text colour, highlight, alignment (left,
centre, right, justify), bullets, numbering, indent and clear formatting.

- Changes save automatically and are what **Export translated file** and **Download Word** deliver (a real .docx with
  the original's page size, margins, tables and stamps).
- Rewording a sentence in the Word page updates its segment, so the translation memory learns it too; changing a
  segment in the list updates its paragraph in the Word page (unless you have reworded that paragraph there).
- **Rebuild** makes the Word page again from the segments (your formatting in the Word page is then lost).
- Works for Word files, PDFs, scans and photos. Every PDF now also gets a Word version when exported.

## Seeing the original next to the translation

On a document's page, **View** offers three layouts (the app remembers your choice):

- *Segments only* - as before.
- *Segments + original* - the original PDF, scan or photo on the left.
- *Original + segments + translation* - plus a live preview of the translated document on the right, in its
  final layout. It updates a few seconds after you edit or approve a segment.

**Arranging the panes:** drag the grey handles between the panes to make any of them wider or narrower (double-click a
handle to go back to the standard sizes); close a side pane with its ✕, or pick another layout in **View**
(segments only · segments + original · all three · segments + translation). The app remembers sizes and layout.
The Word page has its own zoom (- / + / Fit, or Ctrl + mouse wheel).

**Word, Excel and text originals** are shown in the Original pane too, read-only: a Word file as its page (text,
tables, pictures and stamps), an Excel file as its sheets (merged cells, bold and coloured cells), a text file as its
paragraphs. Click a segment and its paragraph or cell is marked and scrolled into view; click a paragraph or cell
and its segment is selected. Zoom with − / + / Fit or Ctrl + wheel; **Open ↗** opens the file in Word or Excel.

The original has viewer tools: zoom (- / + / Fit, or Ctrl + mouse wheel; zoomed pages are drawn sharper), page
navigation (◀ ▶ or type a page number), rotate (for sideways scans) and Open ↗ for the file in its own window.

Click a segment (or move into it with the keyboard) and both pages scroll to it, with its area marked in orange.
For Word and Excel files the page view is not available; export and open the file in Word or Excel.

## Arranging segments

- **Double-click the source text** of a segment to fix it (OCR mistakes). Ctrl/⌘+Enter saves, Esc cancels.
- **Split:** while editing, put the cursor where the segment should be cut and click **✂ Split at cursor**.
  Both parts are translated again. On export they go back into the original's place, one after the other.
- **Merge:** **⤓ Merge with next**, or tick several segments and click **⤓ Merge selected** (they don't have to
  be next to each other; they are joined in list order).
- **Move:** drag a segment by its number (⋮⋮) and drop it above or below another one, or use the **↑ ↓** buttons.
  For scans, the Word file follows your order (tables and pictures stay where they are on the page). For Word,
  Excel and PDF originals each text stays in its own place in the file; the order only changes the list.

## Speed on a laptop

- **Scanned pages are read several at a time**, one per processor core (up to 4), instead of one after another.
- **Short lines** (table cells, headings, list lines) are sent to the model **several in one request**. If the model
  answers a group badly, those lines are translated one by one, so nothing is lost.
- **Lines with no words** (numbers, dates, codes) are copied without asking the model.
- The same sentence appearing twice is translated once.
- **The translation model is loaded while the document is still being read**, so translating starts at once.
- The model's answer is capped at a sensible length, so a model that starts repeating itself can't run for minutes.
- While translating you see **"about N min left"**; at the end, how long it took.
- **The biggest speed-up**: a smaller model. On a laptop without a graphics card `translategemma:4b` is about
  3 times faster than `translategemma:12b` (Settings → Model). The app suggests it when translating is slow.

The first two can be switched off in Settings → Speed.

## Checking the translation before you send it

Every sentence is checked automatically when it is translated or edited; the warning shows under it.
**✓ Check translation** (top of the document) checks the whole document again, with today's glossary, and lists
every problem, grouped by kind. Click a kind to see only those, click a line to jump to that sentence.

What it checks (no AI model, so it is instant):

- **Numbers** - every number in the source is in the translation, and none was added.
- **Number format** - 3.250 (Vietnamese/Russian: three thousand) left as 3.250 in English (three point two five),
  3,5 written the Vietnamese way in English, and so on. It tells you how to write it.
- **Dates** - day, month and year match, also when the month is written as a word (ngày 15 tháng 12 → December 15
  → 15 декабря). A date like 05/12/2026 in English is flagged because it can be read two ways.
- **Amounts and currency** - tỷ / triệu / nghìn (billion / million / thousand), đồng / USD / rúp and % are not lost.
- **Glossary** - your terms are used, forbidden translations are not.
- **Not translated** - empty sentences, a sentence left as it was, Vietnamese or Russian words left in the translation.
- **List numbers, brackets, quotes, punctuation** - "1." / "a)" kept at the start, colons and question marks at
  the end, brackets closed, quotes kept, no double spaces or repeated words, a capital letter at the start.

If a warning is fine (for example a name you keep in Vietnamese), click **ignore** next to it: it is hidden for that
sentence only. "show them again" in the report brings ignored warnings back.
**Export** runs the check first and asks before exporting a file that still has warnings.

## Using translations you already have (Align)

Old documents and their verified translations are the best teacher. **Align** (top menu) turns them into translation
memory:

1. Choose the original and its verified translation (Word gives the best results; PDFs, scans and Excel work too).
2. The program pairs the sentences - by their length and by "anchors" that survive translation: numbers and dates
   (25 tháng 02 năm 2026 = February 25, 2026 = 25 февраля 2026), codes and names (115/QĐ-SCT, SMP-HH). It copes
   with a sentence translated as two, paragraphs left out, and notes added by the translator.
3. Check the pairs: green = reliable (pre-selected), yellow/red = please check. Edit either side, join pairs, untick
   wrong ones. If the two files are not translations of each other, the program says so and selects nothing.
4. **Add selected pairs to memory.** From then on identical sentences are filled in automatically and similar ones
   guide the model to your company's wording. The pairs also become training data (Learning -> training.jsonl) if you
   later fine-tune a model.


**Arranging the columns.** When one side is shifted (for example the scan read two header lines as one, so every
line below is paired with the wrong partner), each column can be arranged on its own. Hover a text:
**⋮⋮** drag it to another row of the same column · **↑ ↓** swap it with the row above/below · **＋** insert an empty
cell (this column moves down one row) · **−** remove the cell (this column moves up) · **⤓** join it with the cell
below · **✂** split it at the cursor. A pair you put together yourself is ticked and marked *paired by you*; rows
that change get a new score. **↶ Undo** (or Ctrl+Z) takes back the last change.
## Many documents at once

Choose or drag **several files at once** on the Documents page, and keep adding more while others are working.
Every file becomes its own document in a queue:

- **Reading** (opening files, OCR of scans) runs alongside **translation**, so new scans are read while others are translated.
- Documents **take turns**: the model translates a few segments of one document, then moves to the next. All of them move
  forward, and a short file is not stuck behind a long report.
- **★ First** puts one document at the front until it is done. **Stop** pauses it (finished segments are kept);
  **Translate** continues it later.
- You can open and review any document while the others are still translating.
- **Export all finished** saves every finished document to the exports folder in one click.
- *Settings → Documents translated at the same time*: keep **1** on 8 GB RAM; 2–4 only on machines with 16 GB+.

If the app or computer is closed in the middle, the whole queue continues where it stopped the next time you open the app.

## It gets smarter as you correct it (Learning page)

The program learns from every correction, in four ways:

1. **Memory:** every segment you approve is saved, and every edit is saved when you export, even without Approve.
   Identical sentences are then filled in automatically. Similar sentences, and sentences that share key terms
   (for example the same equipment name), are given to the model as examples of your wording.
2. **Glossary:** terms are forced into every translation and checked by QA.
3. **Correction rules:** the program compares what the model wrote with what you kept. Changes you make again and again
   (for example "áp lực vỉa" → "áp suất vỉa") appear on the **Learning** page as suggestions:
   - **Always fix** turns the change into a rule. The rule is applied to every new translation, told to the model as
     preferred wording, and checked by QA.
   - **Glossary…** also records the source-language term.
   - **Ignore** hides the suggestion.
4. **Progress:** the Learning page shows, week by week, how many machine translations you accepted without changes.
   As the memory, glossary and rules grow, that number goes up.

*Download training data* exports all approved translations as one file (JSONL). It can be used later to train a
model on your own documents, and it stays on this computer.

## Memory & Glossary (how it learns your style)

- **Translation memory**: every approved segment is stored. An identical sentence later is filled in
  automatically (shown as *memory 100%*). Similar sentences (default ≥ 70 %) are given to the model as
  examples, so it copies your wording and terminology.
- **Import from Trados**: in Trados Studio, export your memory as **TMX** (Translation Memories view → Export),
  then *Memory & Glossary → Import*. TBX termbases and CSV/XLSX glossaries (columns `vi, en, ru, note`) work too.
- **Glossary**: terms are forced into the translation, and QA warns if one is missing.
  Use *Never use* for wrong translations you want flagged. A starter oil & gas glossary is in
  `glossary_starter.csv` — review it, then import it.
- **Style rules** per target language and the subject area are in *Settings*.
- Export your memory (TMX) and glossary (CSV) any time to back them up or open them in Trados.

## Models

Change the model in *Settings* (use *Test model* to check quality on your own sentence). Options:
`translategemma:4b` (fast, 3.3 GB), `translategemma:12b` (recommended, 8.1 GB), `translategemma:27b`
(best, 17 GB, needs 32 GB+ RAM). Any other Ollama model also works, e.g. a Qwen or Gemma model.
Download with `ollama pull <name>` while online.

## Security notes

- All data stays in `~/Library/Application Support/OfflineTranslator`: `translator.db` (memory, glossary, segments)
  and `jobs/` (your files). Back up that folder (or export the TMX) to keep your memory safe.
  Turn on **FileVault** (System Settings → Privacy & Security) so the disk is encrypted.
- Delete a document in the app when you no longer need it; its memory entries are kept.
- For a strict air-gap, turn off Wi-Fi while working, or block Ollama's outgoing connections with a firewall
  such as LuLu. Neither the app nor the model needs the internet after installation.
- If your organisation has rules on AI tools, follow them: get approval before using it on confidential documents.

## Updating

Unzip the new version over this folder (keep `.venv`), then run `./install.sh` (Windows: `install.bat`) again and
answer **n** when it offers to download the model. This also installs any new Python packages (this version needs
`numpy`). Your data is not affected. Documents you already imported keep their old layout; delete and re-add a
scan to get the new formatted output.

## Files

```
otranslate/
  app.py          web interface (Flask, 127.0.0.1 only)
  project.py      document jobs: extract → translate → review → export
  engine.py       prompt building + local Ollama client (refuses non-local hosts)
  memory.py       translation memory, glossary, TMX/TBX/CSV import-export
  qa.py           automatic checks
  ocr.py          Tesseract OCR for scans (with image clean-up)
  scanlayout.py   layout of a scan: tables, columns, list rows, alignment, bold, stamps
  ocr_vision.py   reads scan blocks with a local AI vision model in Ollama (checked against the page)
  word_edit.py    the translation as an editable Word page: docx <-> HTML for the in-app editor
  align.py        pairs an original with its translation for the memory (Align page)
  vi_fix.py       Vietnamese accent correction for OCR (word lists in otranslate/data/, Apache-2.0, underthesea)
  formats/        docx, xlsx, pdf (digital + scanned), txt; scan_docx.py rebuilds a scan as Word
tests/            python3 tests/test_pipeline.py  (runs without a model)
```

## Known limits (version 1)

- Word: text inside hyperlinks, fields and SmartArt is left untranslated; segments are whole paragraphs.
- PDF: very dense layouts may need the font to shrink to fit; check the output.
- OCR quality depends on scan quality (300 dpi recommended). Handwriting is not supported.
- Scans: tables need printed ruling lines to be rebuilt as tables; borderless tables come out as aligned text.
  Merged table cells are rebuilt as separate cells.
- Excel: charts and images in .xlsx files may be dropped by the Excel library; keep the original.

## Licence and credits

Offline Translator is released under the MIT licence (see `LICENSE`), © 2026 Sofia Le.

- The Vietnamese word lists in `otranslate/data/vi_words.txt` (Viet74K) and `vi_common.txt` (Viet11K) come from the
  [underthesea](https://github.com/undertheseanlp/underthesea) project and are used under the Apache License 2.0.
- Translation runs on models served locally by [Ollama](https://ollama.com) (e.g. TranslateGemma); scans are read
  with [Tesseract OCR](https://github.com/tesseract-ocr/tesseract). These are installed separately and keep their
  own licences.
