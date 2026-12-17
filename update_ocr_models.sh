#!/bin/bash
# Installs the high-accuracy OCR language files (Tesseract "tessdata_best") for Vietnamese, Russian
# and English into ./tessdata next to the app. Measured on Vietnamese fax scans: accented words read
# correctly went from 35% (standard files) to 88%. Needs internet once (~43 MB).
cd "$(dirname "$0")"
mkdir -p tessdata
ok=1
for l in vie rus eng; do
  f="tessdata/$l.traineddata"
  if [ -f "$f" ] && [ "$(wc -c < "$f")" -gt 9000000 ]; then echo "  OCR $l (high accuracy): already installed"; continue; fi
  echo "Downloading high-accuracy OCR model: $l ..."
  if curl -fL --retry 2 -o "$f.part" "https://github.com/tesseract-ocr/tessdata_best/raw/main/$l.traineddata" \
     && [ "$(wc -c < "$f.part")" -gt 9000000 ]; then mv "$f.part" "$f"; echo "  OCR $l: OK"
  else rm -f "$f.part"; echo "  !! $l could not be downloaded"; ok=0; fi
done
[ $ok = 1 ] && echo "High-accuracy OCR models are ready. Restart Offline Translator." \
             || echo "Some models could not be downloaded; the app keeps using the ones it has."
