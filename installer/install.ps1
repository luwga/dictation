param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [switch]$SkipModels,
    [switch]$NoShortcut
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$uv = Join-Path $here 'uv.exe'
$python = Join-Path $InstallDir '.venv\Scripts\python.exe'

function Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Run($exe, $arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed: $exe $arguments" }
}

Write-Host 'Dictation setup' -ForegroundColor Green
Write-Host "Install folder: $InstallDir"

if (-not (Test-Path $uv)) { throw "uv.exe not found next to install.ps1" }
if (-not (Test-Path (Join-Path $InstallDir 'dictation.py'))) { throw "dictation.py not found in $InstallDir" }

$gpu = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if (-not $gpu) {
    Write-Host 'Warning: nvidia-smi not found. Recognition needs an NVIDIA GPU with CUDA 12.8+.' -ForegroundColor Yellow
}

Step 'Installing Python 3.13'
Run $uv @('python', 'install', '3.13')

Step 'Creating the virtual environment'
if (Test-Path $python) { Remove-Item -Recurse -Force (Join-Path $InstallDir '.venv') }
Run $uv @('venv', (Join-Path $InstallDir '.venv'), '--python', '3.13')

Step 'Installing PyTorch for CUDA 12.8 (about 2.6 GB, one time)'
Run $uv @('pip', 'install', '--python', $python, 'torch', 'torchaudio', '--index-url', 'https://download.pytorch.org/whl/cu128')

Step 'Checking CUDA'
& $python -c "import torch; print('torch', torch.__version__); print('cuda', torch.cuda.is_available())"
if ($LASTEXITCODE -ne 0) { throw 'PyTorch failed to start.' }

Step 'Installing the remaining dependencies'
Run $uv @('pip', 'install', '--python', $python, '-r', (Join-Path $InstallDir 'requirements.txt'))

Step 'Installing the gigaam package'
$thirdParty = Join-Path $InstallDir 'third_party'
$repo = Join-Path $thirdParty 'GigaAM-main'
if (-not (Test-Path $repo)) {
    New-Item -ItemType Directory -Force -Path $thirdParty | Out-Null
    $zip = Join-Path $env:TEMP 'GigaAM-main.zip'
    Write-Host 'Downloading GigaAM sources from GitHub'
    Invoke-WebRequest -Uri 'https://codeload.github.com/salute-developers/GigaAM/zip/refs/heads/main' -OutFile $zip
    Expand-Archive -Path $zip -DestinationPath $thirdParty -Force
    Remove-Item $zip -Force
}
Run $uv @('pip', 'install', '--python', $python, '--no-deps', '-e', $repo)

if (-not $SkipModels) {
    Step 'Downloading models and warming them up (about 850 MB)'
    Push-Location $InstallDir
    try {
        & $python -c "import dictation as d; s=d.Settings(); d.StreamingASR(s).warmup(); d.make_corrector(s); print('models ready')"
        if ($LASTEXITCODE -ne 0) { throw 'Models failed to load.' }
    } finally {
        Pop-Location
    }
}

if (-not $NoShortcut) {
    Step 'Creating shortcuts'
    $shell = New-Object -ComObject WScript.Shell
    $startMenu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
    $link = $shell.CreateShortcut((Join-Path $startMenu 'Dictation.lnk'))
    $link.TargetPath = Join-Path $InstallDir '.venv\Scripts\pythonw.exe'
    $link.Arguments = '"' + (Join-Path $InstallDir 'dictation.py') + '"'
    $link.WorkingDirectory = $InstallDir
    $icon = Join-Path $InstallDir 'dictation.ico'
    if (Test-Path $icon) { $link.IconLocation = $icon }
    $link.Description = 'Local dictation: GigaAM-v4 + SAGE'
    $link.Save()
    Write-Host 'Start Menu shortcut created.'
}

Write-Host "`nReady. Launch Dictation from the Start Menu, then press Ctrl+Alt+D." -ForegroundColor Green

