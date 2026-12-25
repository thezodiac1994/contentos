# Clear hold and run one worker step (usually preflight → uploading).
param(
  [Parameter(Mandatory = $true)][string]$VideoId,
  [double]$MaxStaticS = 40
)

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root
$env:Path = "$Root\.venv\Scripts;" + [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
if (Test-Path ".env") {
  Get-Content .env | ForEach-Object {
    if ($_ -match '^\s*([^#=]+)=(.*)$') {
      $n = $matches[1].Trim()
      if ($n -in @('PATH','PYTHONPATH','PYTHONHOME')) { return }
      Set-Item -Path "env:$n" -Value $matches[2].Trim().Trim('"')
    }
  }
}
if (-not $env:CONTENTOS_DB_SCHEMA) { $env:CONTENTOS_DB_SCHEMA = "contentos" }
$env:CONTENTOS_TTS = "elevenlabs"
$env:CONTENTOS_ALIGNER = "whisperx"
$env:CONTENTOS_MAX_STATIC_S = "$MaxStaticS"

$py = Join-Path $Root ".venv\Scripts\python.exe"
& $py (Join-Path $Root "clear_hold.py") $VideoId
& $py -m contentos.pipeline.run --force-restart $VideoId --once
& $py -m contentos.pipeline.status $VideoId
& $py (Join-Path $Root "diagnose_master.py") $VideoId