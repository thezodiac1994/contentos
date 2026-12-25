# Progress + spend for one video. Usage:
#   .\scripts\watch-video.ps1 877c549c-00ea-4eae-9abe-45ba483ae357
#   .\scripts\watch-video.ps1 877c549c-00ea-4eae-9abe-45ba483ae357 -Watch 60
param(
  [Parameter(Mandatory = $true, Position = 0)]
  [string]$VideoId,
  [alias("w")]
  [double]$Watch = 0
)

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

$env:Path = "$Root\.venv\Scripts;" +
  [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
  [System.Environment]::GetEnvironmentVariable("Path", "User")

if (Test-Path ".env") {
  Get-Content .env | ForEach-Object {
    if ($_ -match '^\s*([^#=]+)=(.*)$') {
      $n = $matches[1].Trim()
      if ($n -in @('PATH', 'PYTHONPATH', 'PYTHONHOME')) { return }
      $v = $matches[2].Trim().Trim('"')
      Set-Item -Path "env:$n" -Value $v
    }
  }
}
if (-not $env:CONTENTOS_DB_SCHEMA) { $env:CONTENTOS_DB_SCHEMA = "contentos" }

$py = Join-Path $Root ".venv\Scripts\python.exe"
if ($Watch -gt 0) {
  & $py -m contentos.pipeline.status $VideoId --watch $Watch
} else {
  & $py -m contentos.pipeline.status $VideoId
}