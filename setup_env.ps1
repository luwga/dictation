# Environment setup: Python 3.13, PyTorch cu128, gigaam, dependencies.
# Run:  powershell -ExecutionPolicy Bypass -File .\setup_env.ps1
# -SkipModels skips the weight download (0.9 GB).

param([switch]$SkipModels)

$ErrorActionPreference = 'Stop'
Set-Location -Path (Split-Path -Parent $MyInvocation.MyCommand.Path)

$venvPython = Join-Path $PWD '.venv\Scripts\python.exe'
$repoDir = Join-Path $PWD 'third_party\GigaAM-main'

function Write-Step($text) { Write-Host "== $text" -ForegroundColor Cyan }

Write-Step 'Checking Python 3.13'
if (-not (Test-Path $venvPython)) {
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if ($uv) {
        uv python install 3.13
        uv venv .venv --python 3.13
    } else {
        # Fallback: system Python 3.13 if present in PATH.
        $py = Get-Command py -ErrorAction SilentlyContinue
        if ($py) { py -3.13 -m venv .venv } else { python -m venv .venv }
    }
}
if (-not (Test-Path $venvPython)) {
    throw 'Could not create .venv. Install Python 3.13 or uv (https://docs.astral.sh/uv/).'
}

function Invoke-Uv($arguments) {
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if ($uv) {
        & uv @arguments
    } else {
        & $venvPython -m pip @arguments
    }
    if ($LASTEXITCODE -ne 0) { throw "Command failed: $arguments" }
}

Write-Step 'Installing PyTorch with CUDA 12.8 (required for RTX 50xx)'
Invoke-Uv @('pip', 'install', '--python', $venvPython, 'torch', 'torchaudio', '--index-url', 'https://download.pytorch.org/whl/cu128')

Write-Step 'Checking that CUDA is visible'
& $venvPython -c "import torch; print('torch', torch.__version__); print('cuda', torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'GPU not found')"
if ($LASTEXITCODE -ne 0) { throw 'PyTorch failed to start.' }

Write-Step 'Installing dependencies'
Invoke-Uv @('pip', 'install', '--python', $venvPython, '-r', 'requirements.txt')

Write-Step 'Installing the gigaam package from the local repository copy'
if (-not (Test-Path $repoDir)) {
    Write-Host 'Local repository copy not found, downloading from GitHub'
    New-Item -ItemType Directory -Force -Path 'third_party' | Out-Null
    $zip = Join-Path $PWD 'third_party\GigaAM-main.zip'
    Invoke-WebRequest -Uri 'https://codeload.github.com/salute-developers/GigaAM/zip/refs/heads/main' -OutFile $zip
    Expand-Archive -Path $zip -DestinationPath 'third_party' -Force
}
# --no-deps: its own onnx/numpy pins are not needed, versions are installed above.
Invoke-Uv @('pip', 'install', '--python', $venvPython, '--no-deps', '-e', $repoDir)

Write-Step 'Checking ffmpeg'
if (Get-Command ffmpeg -ErrorAction SilentlyContinue) {
    Write-Host 'ffmpeg found: mp3 and m4a can be read' -ForegroundColor DarkGray
} else {
    Write-Host 'ffmpeg not found. wav, flac and ogg still work, mp3 will not open.' -ForegroundColor Yellow
    Write-Host 'Optional: winget install Gyan.FFmpeg -e' -ForegroundColor Yellow
}

if (-not $SkipModels) {
    Write-Step 'Downloading weights and warming up models (about 850 MB)'
    $env:PYTHONUTF8 = '1'
    & $venvPython -c "import dictation as d; s=d.Settings(); d.StreamingASR(s).warmup(); d.Corrector(s); print('models ready')"
    if ($LASTEXITCODE -ne 0) { throw 'Models failed to load.' }
}

Write-Step 'Done'
Write-Host 'Run:  .\.venv\Scripts\python.exe dictation.py'
Write-Host 'The app then lives in the tray; Ctrl+Alt+D shows the window.'

