# Installs the high-accuracy OCR language files (Tesseract "tessdata_best") for Vietnamese, Russian
# and English into .\tessdata next to the app. Measured on Vietnamese fax scans: accented words read
# correctly went from 35% (standard files) to 88%. Needs internet once (~43 MB).
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$TD = Join-Path $Root "tessdata"
New-Item -ItemType Directory -Force -Path $TD | Out-Null
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ok = $true
foreach ($l in @("vie", "rus", "eng")) {
    $dst = Join-Path $TD "$l.traineddata"
    if ((Test-Path $dst) -and ((Get-Item $dst).Length -gt 9000000)) { Write-Host "  OCR $l (high accuracy): already installed"; continue }
    Write-Host "Downloading high-accuracy OCR model: $l ..."
    $tmp = "$dst.part"
    try {
        Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/tesseract-ocr/tessdata_best/raw/main/$l.traineddata" -OutFile $tmp
        if ((Get-Item $tmp).Length -gt 9000000) { Move-Item -Force $tmp $dst; Write-Host "  OCR ${l}: OK" }
        else { Remove-Item $tmp -ErrorAction SilentlyContinue; Write-Host "  !! $l download incomplete" -ForegroundColor Yellow; $ok = $false }
    } catch { Write-Host "  !! $l could not be downloaded: $_" -ForegroundColor Yellow; $ok = $false }
}
if ($ok) { Write-Host "High-accuracy OCR models are ready. Restart Offline Translator." -ForegroundColor Green }
else { Write-Host "Some models could not be downloaded; the app keeps using the ones it has." -ForegroundColor Yellow }
