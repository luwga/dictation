# Установка окружения: Python 3.13, PyTorch cu128, gigaam, зависимости.
# Запуск:  powershell -ExecutionPolicy Bypass -File .\setup_env.ps1
# Флаг -SkipModels пропускает скачивание весов (0.9 ГБ).

param([switch]$SkipModels)

$ErrorActionPreference = 'Stop'
Set-Location -Path (Split-Path -Parent $MyInvocation.MyCommand.Path)

$venvPython = Join-Path $PWD '.venv\Scripts\python.exe'
$repoDir = Join-Path $PWD 'third_party\GigaAM-main'

function Write-Step($text) { Write-Host "== $text" -ForegroundColor Cyan }

Write-Step 'Проверяю Python 3.13'
if (-not (Test-Path $venvPython)) {
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if ($uv) {
        uv python install 3.13
        uv venv .venv --python 3.13
    } else {
        # Запасной путь: системный Python 3.13, если он есть в PATH.
        $py = Get-Command py -ErrorAction SilentlyContinue
        if ($py) { py -3.13 -m venv .venv } else { python -m venv .venv }
    }
}
if (-not (Test-Path $venvPython)) {
    throw 'Не удалось создать .venv. Установите Python 3.13 или uv (https://docs.astral.sh/uv/).'
}

function Invoke-Uv($arguments) {
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if ($uv) {
        & uv @arguments
    } else {
        & $venvPython -m pip @arguments
    }
    if ($LASTEXITCODE -ne 0) { throw "Команда завершилась с ошибкой: $arguments" }
}

Write-Step 'Ставлю PyTorch с CUDA 12.8 (для RTX 50xx обязателен cu128 или новее)'
Invoke-Uv @('pip', 'install', '--python', $venvPython, 'torch', 'torchaudio', '--index-url', 'https://download.pytorch.org/whl/cu128')

Write-Step 'Проверяю, что CUDA видна'
& $venvPython -c "import torch; print('torch', torch.__version__); print('cuda', torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'GPU не найдена')"
if ($LASTEXITCODE -ne 0) { throw 'PyTorch не запустился.' }

Write-Step 'Ставлю зависимости'
Invoke-Uv @('pip', 'install', '--python', $venvPython, '-r', 'requirements.txt')

Write-Step 'Ставлю пакет gigaam из локальной копии репозитория'
if (-not (Test-Path $repoDir)) {
    Write-Host 'Копии репозитория нет, скачиваю с GitHub'
    New-Item -ItemType Directory -Force -Path 'third_party' | Out-Null
    $zip = Join-Path $PWD 'third_party\GigaAM-main.zip'
    Invoke-WebRequest -Uri 'https://codeload.github.com/salute-developers/GigaAM/zip/refs/heads/main' -OutFile $zip
    Expand-Archive -Path $zip -DestinationPath 'third_party' -Force
}
# --no-deps: свои пины onnx/numpy не нужны, версии уже стоят выше.
Invoke-Uv @('pip', 'install', '--python', $venvPython, '--no-deps', '-e', $repoDir)

Write-Step 'Проверяю ffmpeg'
if (Get-Command ffmpeg -ErrorAction SilentlyContinue) {
    Write-Host 'ffmpeg найден: можно читать mp3 и m4a' -ForegroundColor DarkGray
} else {
    Write-Host 'ffmpeg не найден. wav, flac и ogg это не мешает, mp3 не откроется.' -ForegroundColor Yellow
    Write-Host 'Поставить при желании: winget install Gyan.FFmpeg -e' -ForegroundColor Yellow
}

if (-not $SkipModels) {
    Write-Step 'Скачиваю веса и прогреваю модели (около 850 МБ)'
    $env:PYTHONUTF8 = '1'
    & $venvPython -c "import dictation as d; s=d.Settings(); d.StreamingASR(s).warmup(); d.Corrector(s); print('models ready')"
    if ($LASTEXITCODE -ne 0) { throw 'Модели не загрузились.' }
}

Write-Step 'Готово'
Write-Host 'Запуск:  .\.venv\Scripts\python.exe dictation.py'
Write-Host 'Дальше приложение живёт в трее, окно вызывает Ctrl+Alt+D.'
