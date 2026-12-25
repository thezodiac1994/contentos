# ContentOS worker environment checks (Windows parity with `make doctor`).
param(
    [switch]$StrictTesseract
)

$ErrorActionPreference = "Continue"
$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repoRoot

Write-Host "=== ContentOS Worker Doctor ==="
$fail = $false

function Test-Cmd {
    param([string]$Label, [string]$Name)
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) {
        Write-Host "[OK]   $Label -> $($cmd.Source)"
    } else {
        Write-Host "[FAIL] $Label ($Name not on PATH)"
        $script:fail = $true
    }
}

Test-Cmd "Python" "python"
Test-Cmd "ffmpeg" "ffmpeg"
if ($StrictTesseract) {
    Test-Cmd "tesseract" "tesseract"
} else {
    $tess = Get-Command tesseract -ErrorAction SilentlyContinue
    if ($tess) { Write-Host "[OK]   tesseract -> $($tess.Source)" }
    else { Write-Host "[WARN] tesseract not on PATH (OCR only; pass -StrictTesseract to fail here)" }
}
Test-Cmd "Node" "node"

if (Get-Command pnpm.ps1 -ErrorAction SilentlyContinue) {
    Write-Host "[OK]   pnpm -> pnpm.ps1"
} elseif (Get-Command pnpm -ErrorAction SilentlyContinue) {
    Write-Host "[OK]   pnpm -> $(Get-Command pnpm | Select-Object -ExpandProperty Source)"
} else {
    Write-Host "[FAIL] pnpm"
    $fail = $true
}

try {
    $pv = python -m pytest --version 2>&1
    Write-Host "[OK]   pytest -> $pv"
} catch {
    Write-Host "[FAIL] pytest"
    $fail = $true
}

if ($env:REMOTION_DIR -and (Test-Path $env:REMOTION_DIR)) {
    Write-Host "[OK]   REMOTION_DIR -> $env:REMOTION_DIR"
} elseif (Test-Path (Join-Path $repoRoot "packages\remotion")) {
    Write-Host "[WARN] REMOTION_DIR unset (using packages\remotion)"
} else {
    Write-Host "[FAIL] REMOTION_DIR / packages\remotion"
    $fail = $true
}

if ($env:CONTENTOS_YT_CLIENT_SECRETS -and (Test-Path $env:CONTENTOS_YT_CLIENT_SECRETS)) {
    Write-Host "[OK]   CONTENTOS_YT_CLIENT_SECRETS -> $env:CONTENTOS_YT_CLIENT_SECRETS"
} else {
    Write-Host "[WARN] CONTENTOS_YT_CLIENT_SECRETS unset (YouTube upload disabled)"
}

if ($fail) {
    Write-Host "Doctor FAILED (fix FAIL lines above)."
    exit 1
}
Write-Host "Doctor OK (WARN lines are fine for render-only work)."
exit 0