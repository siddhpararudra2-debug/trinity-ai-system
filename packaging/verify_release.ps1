# Verify a Trinity release (M10 gate): either a published GitHub Release
# (download, check SHA256SUMS, unzip, smoke) or a locally built portable zip
# (-BundleZip: unzip and smoke the exact artifact that would be published).
# Usage:
#   powershell -ExecutionPolicy Bypass -File packaging/verify_release.ps1 [-Version 0.9.0]
#   powershell -ExecutionPolicy Bypass -File packaging/verify_release.ps1 -BundleZip packaging/dist/TrinityAI-1.0.0-win64.zip
param(
    [string]$Version = "",
    [string]$Owner = "siddhpararudra2-debug",
    [string]$Repo = "trinity-ai-system",
    [string]$BundleZip = "",
    [switch]$KeepTemp
)
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$root = Resolve-Path (Join-Path $PSScriptRoot "..")
if (-not $Version) {
    $toml = Get-Content (Join-Path $root "pyproject.toml") -Raw
    if ($toml -match '(?m)^version\s*=\s*"([^"]+)"') { $Version = $Matches[1] }
    if (-not $Version) { $Version = "1.0.0" }
}

$work = Join-Path $env:TEMP "opencode\m10-verify\$Version"
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory -Path $work -Force | Out-Null

$zip = "TrinityAI-$Version-win64.zip"
if ($BundleZip) {
    if (-not (Test-Path $BundleZip)) { throw ("bundle zip not found: {0}" -f $BundleZip) }
    Write-Host ("==> local artifact {0}" -f $BundleZip)
    Copy-Item $BundleZip (Join-Path $work $zip) -Force
} else {
    $base = "https://github.com/$Owner/$Repo/releases/download/v$Version"
    $files = @("SHA256SUMS.txt", $zip, "TrinityAI-$Version-win64-setup.exe")
    foreach ($f in $files) {
        Write-Host ("==> download {0}" -f $f)
        Invoke-WebRequest -Uri "$base/$f" -OutFile (Join-Path $work $f)
    }

    # --- SHA-256 manifest check ---------------------------------------------
    Write-Host "==> sha256"
    $ok = $true
    foreach ($line in (Get-Content (Join-Path $work "SHA256SUMS.txt"))) {
        if (-not $line.Trim()) { continue }
        $hash, $name = $line.Trim() -split "\s+", 2
        $name = $name.Trim().TrimStart("*")
        $local = Join-Path $work $name
        if (-not (Test-Path $local)) { Write-Host ("MISSING {0}" -f $name); $ok = $false; continue }
        $actual = (Get-FileHash $local -Algorithm SHA256).Hash.ToLower()
        if ($actual -eq $hash.ToLower()) {
            Write-Host ("  ok    {0}" -f $name)
        } else {
            Write-Host ("  FAIL  {0}: expected {1}, got {2}" -f $name, $hash, $actual)
            $ok = $false
        }
    }
    if (-not $ok) { throw "SHA256SUMS verification FAILED" }
}

# --- unzip + smoke the bundle as published ----------------------------------
Write-Host "==> unzip"
Expand-Archive -Path (Join-Path $work $zip) -DestinationPath $work -Force
$bundle = Get-ChildItem $work -Directory |
    Where-Object { Test-Path (Join-Path $_.FullName "api") } |
    Select-Object -First 1
if (-not $bundle) { throw "unzipped bundle has no api/ directory" }
Write-Host ("==> smoke against {0}" -f $bundle.FullName)
& python (Join-Path $PSScriptRoot "smoke_bundle.py") $bundle.FullName
if ($LASTEXITCODE -ne 0) { throw "bundle smoke FAILED" }

Write-Host ("M10 GATE: PASS (v{0} verified)" -f $Version)
if (-not $KeepTemp) { Remove-Item $work -Recurse -Force }
