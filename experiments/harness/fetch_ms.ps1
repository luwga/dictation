# Скачивание весов с ModelScope короткими диапазонами (HTTP Range).
#
# Замеры на этой сети: одна длинная загрузка живёт 15-90 секунд и обрывается,
# а короткие запросы по 256 МБ отдают 13-90 МБ/с. Поэтому качаем кусками:
# каждый кусок — отдельный короткий запрос с повторами, результат дописывается
# в файл. Обрыв сети стоит не весь файл, а один кусок.
#
#   powershell -ExecutionPolicy Bypass -File experiments\harness\fetch_ms.ps1
#   powershell ... -Only "Qwen/Qwen3-1.7B"

param(
  [string]$Only = "",
  [int]$ChunkMB = 256,
  [int]$Retries = 12
)

$ErrorActionPreference = "Continue"
$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$root = "D:\Speech reconising\.models\ms"
$base = "https://modelscope.cn/models/{0}/resolve/master/{1}"

$plan = [ordered]@{
  "Qwen/Qwen3-1.7B" = @(
    "model.safetensors.index.json", "config.json", "generation_config.json",
    "tokenizer_config.json", "tokenizer.json", "vocab.json", "merges.txt",
    "model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors"
  )
  "google/gemma-3-1b-it" = @(
    "config.json", "generation_config.json", "added_tokens.json", "special_tokens_map.json",
    "tokenizer_config.json", "tokenizer.json", "tokenizer.model", "model.safetensors"
  )
  "Qwen/Qwen3-4B-Instruct-2507" = @(
    "model.safetensors.index.json", "config.json", "generation_config.json",
    "tokenizer_config.json", "tokenizer.json", "vocab.json", "merges.txt",
    "model-00001-of-00003.safetensors", "model-00002-of-00003.safetensors", "model-00003-of-00003.safetensors"
  )
  "google/gemma-3-4b-it" = @(
    "config.json", "generation_config.json", "added_tokens.json", "special_tokens_map.json",
    "tokenizer_config.json", "tokenizer.json", "tokenizer.model",
    "model.safetensors.index.json",
    "model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors"
  )
  "Qwen/Qwen3-4B" = @(
    "model.safetensors.index.json", "config.json", "generation_config.json",
    "tokenizer_config.json", "tokenizer.json", "vocab.json", "merges.txt",
    "model-00001-of-00003.safetensors", "model-00002-of-00003.safetensors", "model-00003-of-00003.safetensors"
  )
}

function Get-RemoteSize([string]$url) {
  $head = curl.exe -sIL --max-time 60 $url 2>$null
  $match = $head | Select-String -Pattern '^content-length:\s*(\d+)' -AllMatches
  if ($match) { return [int64]($match.Matches | Select-Object -Last 1).Groups[1].Value }
  # Для больших файлов сервер отдаёт размер только в Content-Range на запрос
  # одного байта: "content-range: bytes 0-0/1999811208".
  $probe = curl.exe -sL --fail --max-time 60 -r "0-0" -D - -o NUL $url 2>$null
  $range = $probe | Select-String -Pattern 'content-range:\s*bytes\s+\d+-\d+/(\d+)'
  if ($range) { return [int64]$range.Matches[0].Groups[1].Value }
  return 0
}

function Get-FilePart([string]$url, [int64]$from, [int64]$to, [string]$target) {
  # Один диапазон — один короткий curl. Возвращает $true, если кусок лёг целиком.
  curl.exe -sL --fail --max-time 300 -r "$from-$to" -o $target $url
  if (-not (Test-Path $target)) { return $false }
  return ((Get-Item $target).Length -eq ($to - $from + 1))
}

foreach ($repo in $plan.Keys) {
  if ($Only -ne "" -and $repo -ne $Only) { continue }
  $dir = Join-Path $root ($repo -replace "/", "--")
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  Write-Output "== $repo"

  foreach ($name in $plan[$repo]) {
    $dest = Join-Path $dir $name
    $url = $base -f $repo, $name
    $expected = Get-RemoteSize $url

    if ((Test-Path $dest) -and $expected -gt 0 -and ((Get-Item $dest).Length -eq $expected)) {
      Write-Output ("   {0}: уже есть ({1:N0} МБ)" -f $name, ($expected / 1MB))
      continue
    }
    if ($expected -eq 0) {
      # Небольшой файл или размер не отдали: качаем целиком с повторами.
      for ($attempt = 1; $attempt -le $Retries; $attempt++) {
        if (Test-Path $dest) { Remove-Item $dest -Force }
        curl.exe -sL --fail --max-time 120 -o $dest $url
        if ((Test-Path $dest) -and (Get-Item $dest).Length -gt 0) { break }
      }
      $got = if (Test-Path $dest) { (Get-Item $dest).Length } else { 0 }
      Write-Output ("   {0}: {1:N0} МБ" -f $name, ($got / 1MB))
      continue
    }

    $started = Get-Date
    $chunk = [int64]$ChunkMB * 1MB
    $part = "$dest.part"
    $stream = [System.IO.File]::Create($dest)
    try {
      $offset = [int64]0
      while ($offset -lt $expected) {
        $to = [Math]::Min($offset + $chunk - 1, $expected - 1)
        $ok = $false
        for ($attempt = 1; $attempt -le $Retries; $attempt++) {
          if (Get-FilePart $url $offset $to $part) { $ok = $true; break }
          Start-Sleep -Milliseconds 300
        }
        if (-not $ok) { throw "кусок $offset-$to не скачался" }
        $bytes = [System.IO.File]::ReadAllBytes($part)
        $stream.Write($bytes, 0, $bytes.Length)
        $offset = $to + 1
      }
    } finally {
      $stream.Close()
      if (Test-Path $part) { Remove-Item $part -Force }
    }
    $got = (Get-Item $dest).Length
    $secs = ((Get-Date) - $started).TotalSeconds
    $flag = if ($got -eq $expected) { "ок" } else { "ОШИБКА" }
    Write-Output ("   {0}: {1} {2:N0} МБ ({3:N1} МБ/с)" -f $name, $flag, ($got / 1MB), (($got / 1MB) / $secs))
  }
}
Write-Output "готово"
