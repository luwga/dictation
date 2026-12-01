# Собирает установщик: подкладывает uv.exe, компилирует Inno Setup.
# Запуск:  powershell -ExecutionPolicy Bypass -File tools\build_installer.ps1
param(
    [string]$Version = "0.1.0"
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

$iscc = Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'
if (-not (Test-Path $iscc)) {
    throw 'Inno Setup 6 not found. Install it: winget install JRSoftware.InnoSetup'
}

$uv = Join-Path $root 'installer\uv.exe'
if (-not (Test-Path $uv)) {
    $found = (Get-Command uv -ErrorAction SilentlyContinue).Source
    if (-not $found) { throw 'uv.exe not found. Install uv or put uv.exe into installer\.' }
    Copy-Item $found $uv
    Write-Host "uv.exe copied from $found"
}

& $iscc "installer\installer.iss" /DAppVersion=$Version
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup compile failed.' }

Get-ChildItem dist | Select-Object Name, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 2) } }
