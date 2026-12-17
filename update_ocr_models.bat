@echo off
title Offline Translator - better OCR models
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows\update_ocr_models.ps1"
pause
