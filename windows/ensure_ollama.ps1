# Starts the local Ollama server if it is not already running (it listens on 127.0.0.1 only).
function Test-Ollama {
    try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 -Uri "http://127.0.0.1:11434/api/tags" | Out-Null; return $true } catch { return $false }
}
if (Test-Ollama) { exit 0 }
$app = "$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe"
$exe = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe"
if (Test-Path $app) { Start-Process $app }
elseif (Test-Path $exe) { $env:OLLAMA_HOST = "127.0.0.1:11434"; Start-Process $exe -ArgumentList "serve" -WindowStyle Hidden }
elseif (Get-Command ollama -ErrorAction SilentlyContinue) { $env:OLLAMA_HOST = "127.0.0.1:11434"; Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden }
else { Write-Host "Ollama is not installed - translation will not work until you install it (see README-Windows)."; exit 0 }
for ($i = 0; $i -lt 15; $i++) { if (Test-Ollama) { exit 0 }; Start-Sleep 1 }
Write-Host "Ollama did not start yet; open the Ollama app from the Start menu if translation fails."
