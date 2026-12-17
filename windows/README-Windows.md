# Offline Translator for Windows (VI · EN · RU)

A private translation workbench for Windows 10/11. It reads Word, Excel, PDF and **scanned** documents,
translates between Vietnamese, English and Russian with a model that runs **on this PC**, keeps the original
layout, and learns from every translation you approve (translation memory + glossary, like Trados).

Nothing is sent to the internet: the app listens only on `127.0.0.1`, the model server (Ollama) runs locally,
and the app refuses to talk to any model server that is not on this computer.

## Install (once, with internet)

1. Unzip the folder somewhere permanent, e.g. `C:\Users\<you>\OfflineTranslator`
   (not inside Downloads if your company cleans it).
2. Double-click **install.bat**. It will:
   - install Python 3.12 if missing (via winget; or install it from python.org with *Add to PATH* ticked),
   - create a private Python environment and install the packages,
   - install **Tesseract OCR** (UB-Mannheim build) and download the Vietnamese, Russian and English OCR data,
   - install **Ollama** and download the translation model:
     `translategemma:12b` on 16 GB+ RAM, `translategemma:4b` on less,
   - put an **Offline Translator** shortcut on the Desktop.

   Windows may ask for administrator permission (UAC) when installing Tesseract or Ollama. If winget is not
   available, the script tells you which installer to download; run install.bat again afterwards.
3. If Windows SmartScreen warns about the .bat file, choose *More info → Run anyway* (the scripts are plain text;
   you can open them in Notepad to check).

After this you can disconnect from the internet. Everything below works offline.

## Use

Open **Offline Translator** from the Start menu or the Desktop (pin it to the taskbar if you like).
It opens in its own window.

**Your work is always saved.** Every translated or edited segment is written to disk immediately. If you close
the app or the PC shuts down in the middle of a document, the next time you open the app it carries on from where
it stopped.

| What | Where |
| --- | --- |
| Memory, glossary, documents in progress, settings | `%APPDATA%\OfflineTranslator` |
| Exported translations (copied automatically) | `Documents\Offline Translator\<document> (EN-VI)\` |

Keep the program folder where it is; the app runs from it. To update, unzip the new version over it and run
install.bat again (answer **n** to the model download). Your data is not affected.

1. **Documents**: choose a file and the languages, press *Start*. Scans and photos are OCR'd automatically.
2. **Review**: source and translation side by side. **Ctrl+Enter** approves and jumps to the next segment;
   approved segments go into the translation memory. **TM** shows memory matches and glossary terms,
   **↻** retranslates one segment, ⚠ marks automatic QA warnings.
3. **Export translated file**: same format and layout as the original (scans also get an editable .docx).

## Reading Vietnamese scans well

Three things make the biggest difference (measured on Vietnamese test scans):

1. **High-accuracy OCR models.** Double-click **update_ocr_models.bat** once, with internet. *Settings → Reading scans* shows
   whether they are installed. On a fax-quality scan, accented words read correctly went from 35% to 88%.
2. **Automatic image clean-up.** Before reading, the app evens out the lighting (so shaded scans and phone photos
   work) and turns faxes into clean black and white. Nothing to set.
3. **"OCR unsure" warnings.** Segments the OCR is not sure about are marked, and doubtful words are highlighted in
   yellow. Choose *Show → OCR unsure* to check them first against *view original*. Fix them with **✎ Edit source**
   before translating, because a wrong source word gives a wrong translation.

Scan at 300 dpi when you can. A clean scan still beats any clean-up.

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

## Memory & Glossary

- Import your Trados memory: in Trados Studio export the TM as **TMX**, then *Memory & Glossary → Import*.
  TBX termbases and CSV/XLSX glossaries (columns `vi, en, ru, note`) work too.
- A starter oil & gas glossary is in `glossary_starter.csv`. Review it, then import it.
- Style rules per language and the subject area are in *Settings*. Use *Test model* there to check quality.

## Models

- `translategemma:4b` (3.3 GB, fast, 8 GB RAM)
- `translategemma:12b` (8.1 GB, recommended, 16 GB RAM)
- `translategemma:27b` (17 GB, best, needs an NVIDIA GPU with ~24 GB or 32 GB+ RAM)

Ollama uses an NVIDIA GPU automatically when one is present. Download other models while online with
`ollama pull <name>` in a Command Prompt, then choose them in *Settings*.

## Security notes

- All your data stays in `%APPDATA%\OfflineTranslator`: `translator.db` (memory, glossary, segments) and `jobs\` (your files).
  Turn on **BitLocker** (or Device Encryption) so the disk is encrypted.
- For a strict air-gap, unplug the network while working, or block Ollama's outgoing connections in
  Windows Defender Firewall (Outbound Rules → New Rule → Program → `%LOCALAPPDATA%\Programs\Ollama\ollama.exe`
  → Block). The app and the model do not need the internet after installation.
- If your organisation has rules on AI tools, follow them: get approval before using it on confidential documents.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| "Cannot reach Ollama" | Open **Ollama** from the Start menu, then reload the page. |
| Scans: "Tesseract is not installed" | Run install.bat again, or install from https://github.com/UB-Mannheim/tesseract/wiki |
| Very slow translation | Switch to `translategemma:4b` in *Settings*; close other heavy programs. |
| App window does not open | Use `Offline Translator.bat` in the program folder; it opens the browser instead and shows errors. |
