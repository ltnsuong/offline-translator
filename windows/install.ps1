# One-time setup on Windows 10/11 (needs internet ONCE). After this the tool works fully offline.
$ErrorActionPreference = "Continue"   # native tools write warnings to stderr; we check exit codes instead
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)   # the app folder (this script is in windows\)
Set-Location $Root
Write-Host "== Offline Translator setup (Windows) ==" -ForegroundColor Cyan

function Have($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function Winget-Install($id) {
    if (-not (Have "winget")) { return $false }
    Write-Host "Installing $id with winget..."
    winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements | Out-Host
    Refresh-Path
    return $true
}

# ---------------------------------------------------------------- 1. Python
function Find-Python {
    foreach ($c in @("py -3.12", "py -3.11", "py -3", "python")) {
        $parts = $c.Split(" ")
        if (-not (Have $parts[0])) { continue }
        try {
            $args2 = @(); if ($parts.Length -gt 1) { $args2 += $parts[1] }
            $ok = & $parts[0] @args2 -c "import sys; print(sys.version_info >= (3,10))" 2>$null
            if ($ok -eq "True") { return $c }
        } catch {}
    }
    return $null
}
$Py = Find-Python
if (-not $Py) {
    if (Winget-Install "Python.Python.3.12") { $Py = Find-Python }
}
if (-not $Py) {
    Write-Host "Python 3.10+ not found. Install it from https://www.python.org/downloads/ (tick 'Add to PATH'), then run install.bat again." -ForegroundColor Red
    exit 1
}
Write-Host "Using Python: $Py"
$parts = $Py.Split(" "); $pyArgs = @(); if ($parts.Length -gt 1) { $pyArgs += $parts[1] }
& $parts[0] @pyArgs -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip -q
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt -q
if ($LASTEXITCODE -ne 0) { Write-Host "Installing Python packages failed (see messages above)." -ForegroundColor Red; exit 1 }
Write-Host "Python packages installed." -ForegroundColor Green
# App window (optional: without it the app opens in the browser instead)
& .\.venv\Scripts\python.exe -m pip install -q "pywebview>=5"
if ($LASTEXITCODE -ne 0) { Write-Host "!! Could not install the app-window package; the app will open in your browser." -ForegroundColor Yellow }

# ---------------------------------------------------------------- 2. Tesseract OCR + Vietnamese/Russian
$TessCandidates = @(
    "$env:ProgramFiles\Tesseract-OCR\tesseract.exe",
    "${env:ProgramFiles(x86)}\Tesseract-OCR\tesseract.exe",
    "$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe"
)
function Find-Tesseract { foreach ($t in $TessCandidates) { if (Test-Path $t) { return $t } }; if (Have "tesseract") { return (Get-Command tesseract).Source }; return $null }
$Tess = Find-Tesseract
if (-not $Tess) { Winget-Install "UB-Mannheim.TesseractOCR" | Out-Null; $Tess = Find-Tesseract }
if (-not $Tess) {
    Write-Host "!! Tesseract not installed. Get it from https://github.com/UB-Mannheim/tesseract/wiki , then run install.bat again." -ForegroundColor Yellow
} else {
    Write-Host "Tesseract: $Tess"
    # High-accuracy language files go into .\tessdata next to the app (no admin rights needed).
    & "$Root\windows\update_ocr_models.ps1"
}

# ---------------------------------------------------------------- 3. Ollama + translation model
$OllamaExe = $null
foreach ($o in @("$env:LOCALAPPDATA\Programs\Ollama\ollama.exe", "$env:ProgramFiles\Ollama\ollama.exe")) { if (Test-Path $o) { $OllamaExe = $o } }
if (-not $OllamaExe -and (Have "ollama")) { $OllamaExe = (Get-Command ollama).Source }
if (-not $OllamaExe) {
    Winget-Install "Ollama.Ollama" | Out-Null
    foreach ($o in @("$env:LOCALAPPDATA\Programs\Ollama\ollama.exe", "$env:ProgramFiles\Ollama\ollama.exe")) { if (Test-Path $o) { $OllamaExe = $o } }
}
if (-not $OllamaExe) {
    Write-Host "!! Ollama not installed. Download it from https://ollama.com/download/windows , open it once, then run install.bat again." -ForegroundColor Yellow
} else {
    & "$Root\windows\ensure_ollama.ps1"
    $ramGB = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)
    $gpu = (Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match "NVIDIA" } | Select-Object -First 1).Name
    $model = if ($ramGB -ge 16) { "translategemma:12b" } else { "translategemma:4b" }
    Write-Host "This PC: $ramGB GB RAM$(if ($gpu) { ", GPU: $gpu" }) -> recommended model: $model"
    if ($gpu -and $ramGB -ge 32) { Write-Host "  (With a 24 GB NVIDIA card you can also try translategemma:27b for the best quality.)" }
    $ans = Read-Host "Download $model now (one time, needs internet)? [Y/n]"
    if ($ans -ne "n" -and $ans -ne "N") {
        & $OllamaExe pull $model
        & .\.venv\Scripts\python.exe -c "from otranslate import config as c; s=c.load_settings(); s['model']='$model'; c.save_settings(s)"
    }
}

# ---------------------------------------------------------------- 3b. IBM Docling is no longer used: remove it
Remove-Item -Force -ErrorAction SilentlyContinue "$Root\install_docling.bat", "$Root\windows\install_docling.ps1"
& .\.venv\Scripts\python.exe -c "import docling" 2>$null
if ($LASTEXITCODE -eq 0) {
    Write-Host "==> Removing IBM Docling (no longer used by the app)..."
    & .\.venv\Scripts\python.exe -m pip uninstall -y -q docling docling-core docling-parse docling-ibm-models easyocr torch torchvision 2>$null
}

# ---------------------------------------------------------------- 4. Shortcuts (Desktop + Start menu)
$pyw = Join-Path $Root ".venv\Scripts\pythonw.exe"
$icon = Join-Path $Root "assets\icon.ico"
try {
    $ws = New-Object -ComObject WScript.Shell
    $places = @([Environment]::GetFolderPath("Desktop"), (Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs"))
    foreach ($place in $places) {
        $lnk = $ws.CreateShortcut((Join-Path $place "Offline Translator.lnk"))
        $lnk.TargetPath = $pyw
        $lnk.Arguments = "-m otranslate.desktop"
        $lnk.WorkingDirectory = $Root
        if (Test-Path $icon) { $lnk.IconLocation = $icon }
        $lnk.Description = "Offline VI-EN-RU document translator"
        $lnk.Save()
    }
    Write-Host "Shortcuts created on the Desktop and in the Start menu (pin it to the taskbar if you like)."
} catch { Write-Host "Could not create shortcuts: $_" }

Write-Host ""
Write-Host "Done. Start 'Offline Translator' from the Start menu or the Desktop." -ForegroundColor Green
Write-Host "Your work is stored in: $env:APPDATA\OfflineTranslator"
Write-Host "Exported translations:   $([Environment]::GetFolderPath('MyDocuments'))\Offline Translator"
