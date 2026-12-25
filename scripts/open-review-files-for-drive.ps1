# Opens Drive folder + Explorer windows for manual upload (no service account).
param(
    [string]$FolderUrl = "https://drive.google.com/drive/folders/10YIWq6e3Y0OdP2TIGKWRA4dqQxAZb-pU",
    [string]$Manifest = "review_manifest.json"
)

$repo = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
if (Test-Path (Join-Path (Get-Location) $Manifest)) {
    $manifestPath = (Resolve-Path $Manifest).Path
} elseif (Test-Path (Join-Path $repo $Manifest)) {
    $manifestPath = (Resolve-Path (Join-Path $repo $Manifest)).Path
} else {
    Write-Error "Run: python scripts/export_review_bundle.py <video-id> --local-only"
    exit 1
}

$json = Get-Content $manifestPath -Raw | ConvertFrom-Json
$mp4 = $json.master.canonical_master_path

Write-Host "Manifest:" $manifestPath
Write-Host "Master MP4:" $mp4
Write-Host "Exists on disk:" $json.master.canonical_master_exists

Start-Process $FolderUrl
Start-Process "explorer.exe" "/select,`"$manifestPath`""
if ($mp4 -and (Test-Path $mp4)) {
    Start-Process "explorer.exe" "/select,`"$mp4`""
} else {
    Write-Warning "Master missing. Run: python diagnose_master.py $($json.video_id)"
}
Write-Host ""
Write-Host "Drag review_manifest.json and the master MP4 into the Drive folder."