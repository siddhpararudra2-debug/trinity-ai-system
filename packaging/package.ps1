# Assembles the portable Trinity distribution (native + api + chat-ui + web)
# and smoke-tests it end to end, then zips it as the release artifact.
# Every step either really happens or the script fails: no half shelves.
#
# Layout contract: the bundled API is the only process. It serves the
# standalone chat UI at "/" and the Next static export at "/app"; both
# directories ship beside api/ and the launcher points TRINITY_CHAT_UI_DIR
# and TRINITY_UI_DIR at them. No Node runtime and no second port.
#
# Usage: powershell -File packaging/package.ps1 [-NativeExe <path>] [-Version <v>]
param(
    [string]$NativeExe = "app/native/build/release-vcpkg/Release/Trinity.exe",
    [string]$Version = "",
    [string]$WinDeployQt = "",
    # M12: signing. PFX from a secret (base64) or plain path; empty = an
    # honest unsigned build. Signing happens BEFORE the smoke and the zip
    # so hashes and the manifest describe the signed bytes.
    [string]$SignPfx = "",
    [string]$SignPfxPassword = ""
)

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..")

if (-not $Version) {
    $toml = Get-Content (Join-Path $root "pyproject.toml") -Raw
    if ($toml -match '(?m)^version\s*=\s*"([^"]+)"') { $Version = $Matches[1] }
    if (-not $Version) { $Version = "1.0.0" }
}
Write-Host ("==> packaging version {0}" -f $Version)

$stage = [System.IO.Path]::GetFullPath((Join-Path $root ("packaging/dist/TrinityAI-" + $Version + "-win64")))
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
New-Item -ItemType Directory -Force -Path $stage | Out-Null

# 1. native engine bundle (also runs the hermetic selftest).
Write-Host "==> native"
$bnArgs = @{ TrinityExe = $NativeExe; OutDir = (Join-Path $stage "native") }
if (-not $WinDeployQt) { $WinDeployQt = $env:TRINITY_WINDEPLOYQT }
if ($WinDeployQt) { $bnArgs.WinDeployQt = $WinDeployQt }
powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "bundle_native.ps1") @bnArgs |
    ForEach-Object { Write-Host ("    {0}" -f $_) }
if ($LASTEXITCODE -ne 0) { throw "native bundling failed" }

# 1b. sign the shipped engine exe BEFORE any hashing/compression (M12).
# TRINITY_SIGN_PFX_TARGET=pfx marks the secret as a base64-encoded PFX;
# any other non-empty value is used as a plain certificate file path.
if (-not $SignPfx) { $SignPfx = $env:TRINITY_SIGN_PFX }
if (-not $SignPfxPassword) { $SignPfxPassword = $env:TRINITY_SIGN_PFX_PASSWORD }
$signArgs = @{ Files = (Join-Path $stage "native\Trinity.exe") }
if ($SignPfx -and $env:TRINITY_SIGN_PFX_TARGET -eq "base64") {
    $sArg = Join-Path $env:TEMP "trinity-sign.pfx"
    [IO.File]::WriteAllBytes($sArg, [Convert]::FromBase64String($SignPfx))
    $signArgs.PfxPath = $sArg
    $signArgs.PfxPassword = $SignPfxPassword
} elseif ($SignPfx) {
    $signArgs.PfxPath = $SignPfx
    $signArgs.PfxPassword = $SignPfxPassword
}
if ($signArgs.PfxPath) {
    powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "sign_files.ps1") @signArgs |
        ForEach-Object { Write-Host ("    {0}" -f $_) }
    if ($LASTEXITCODE -ne 0) { throw "signing failed" }
} else {
    Write-Host "    unsigned build: no TRINITY_SIGN_PFX configured (waiting on the M12 certificate)"
}

# 2. backend: frozen uvicorn process.
Write-Host "==> api"
Write-Host "    pyinstaller"
# Build-env identity check AT BUILD TIME (the deps step's environment is
# not necessarily what this step resolves): which python runs the build,
# which pyinstaller, where OCP sits. A missing OCP must stop the build
# HERE - a PyInstaller run on a kernel-less env still "succeeds" and
# produces a bundle that silently lacks the STEP engine.
$identityOut = & python -c "import sys, PyInstaller, OCP; print('exe:', sys.executable); print('ver:', sys.version.split()[0]); print('PyInstaller:', PyInstaller.__file__); print('OCP:', OCP.__file__)" 2>&1
$identityExit = $LASTEXITCODE
$identityOut | ForEach-Object { Write-Host ("    build-env: {0}" -f $_) }
if ($identityExit -ne 0) {
    Write-Host ("::error ::build-env identity check FAILED (exit {0}): OCP/PyInstaller not importable by the PyInstaller python - aborting BEFORE the build" -f $identityExit)
    throw "build-env identity check failed: the STEP kernel python is not the one PyInstaller will use"
}
# Full PyInstaller log captured to a file: diagnose collection failures
# without re-running a 10-minute build. PS 5.1 turns native stderr
# records into terminating errors under Stop + 2>&1, so EAP drops to
# Continue for the duration of the PyInstaller call.
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$log = Join-Path (Join-Path $PSScriptRoot "dist") "pyi-build.log"
try {
    $pyiOut = & python -m PyInstaller (Join-Path $PSScriptRoot "trinity-api.spec") --noconfirm `
        --distpath (Join-Path $PSScriptRoot "dist") --workpath (Join-Path $PSScriptRoot "build") *>&1 |
        ForEach-Object { "$_" }
} finally {
    $ErrorActionPreference = $prevEap
}
$pyiOut | Set-Content -Path $log -Encoding utf8
if (-not (Test-Path (Join-Path $PSScriptRoot "dist/trinity-api/trinity-api.exe"))) {
    throw "PyInstaller produced no trinity-api.exe"
}
# M11 proof point: the kernel must have been collected, and separately
# its TK DLL payload must have followed it. Distinguish these two so a
# runner failure says exactly which half is broken.
$internal = Join-Path $PSScriptRoot "dist/trinity-api/_internal"
$ocpPyds = @(Get-ChildItem $internal -Recurse -Filter "*.pyd" |
    Where-Object { $_.Directory.Name -eq "OCP" -or $_.Name -like "OCP*" })
$tkDlls = @(Get-ChildItem $internal -Recurse -Filter "TK*.dll")
Write-Host ("OCP collected: {0} pyd, {1} TK dll" -f $ocpPyds.Count, $tkDlls.Count)
if ($ocpPyds.Count -eq 0) {
    Write-Output "::error ::OCP was NOT collected by PyInstaller"
    $tail = @($pyiOut | Select-Object -Last 6) -join ('  |  ')
    for ($i = 0; $i -lt $tail.Length; $i += 460) {
        $len = [Math]::Min(460, $tail.Length - $i)
        Write-Output ("::error ::pyi-tail: " + $tail.Substring($i, $len))
    }
    exit 1
}
if ($tkDlls.Count -eq 0) {
    Write-Output "::error ::OCP pyds collected but no TK*.dll - binary dependency scan failed"
    exit 1
}
New-Item -ItemType Directory -Force -Path (Join-Path $stage "api") | Out-Null
Copy-Item (Join-Path $PSScriptRoot "dist/trinity-api/*") (Join-Path $stage "api") -Recurse -Force
# M13: stamp the version the running installation reports. The updater
# compares this against the release manifest.
Set-Content -Path (Join-Path $stage "api/_internal/config/app_version.txt") -Value $Version -Encoding Ascii

# 3. UI: always build a fresh Next.js static export. Reusing an old out/
# would ship a workspace whose basePath or assets do not match this build.
Write-Host "==> web"
Write-Host "    building static export (TRINITY_STATIC_EXPORT=1)"
Push-Location (Join-Path $root "frontend")
try {
    $env:TRINITY_STATIC_EXPORT = "1"
    $env:NEXT_PUBLIC_TRINITY_API_URL = "/api"
    & npm.cmd run build 2>&1 | Select-Object -Last 4 | ForEach-Object { Write-Host ("    {0}" -f $_) }
    if ($LASTEXITCODE -ne 0) { throw "npm run build failed" }
} finally {
    $env:TRINITY_STATIC_EXPORT = $null
    $env:NEXT_PUBLIC_TRINITY_API_URL = $null
    Pop-Location
}
if (-not (Test-Path (Join-Path $root "frontend/out/index.html"))) {
    throw "static export produced no frontend/out/index.html"
}
New-Item -ItemType Directory -Force -Path (Join-Path $stage "web") | Out-Null
Copy-Item (Join-Path $root "frontend/out/*") (Join-Path $stage "web") -Recurse -Force
# The standalone chat UI is the front door at "/", so it ships as chat-ui/
# beside the Next export instead of inside it. Only the two servable files
# are copied; TypeScript sources, docs and screenshots stay out.
New-Item -ItemType Directory -Force -Path (Join-Path $stage "chat-ui") | Out-Null
Copy-Item (Join-Path $root "chat-ui/chatbot.ui.html") (Join-Path $stage "chat-ui") -Force
Copy-Item (Join-Path $root "chat-ui/chatbot.ui.js") (Join-Path $stage "chat-ui") -Force
foreach ($required in @("chat-ui/chatbot.ui.html", "chat-ui/chatbot.ui.js", "web/index.html")) {
    if (-not (Test-Path (Join-Path $stage $required))) {
        throw "distribution is missing $required"
    }
}

# 4. Launcher: set the bundle environment, then start the single API
# process that serves both UIs and the native bridge.
Write-Host "==> launcher"
$bat = @'
@echo off
setlocal
set HERE=%~dp0
if "%TRINITY_API_PORT%"=="" set TRINITY_API_PORT=8000
set TRINITY_UI_DIR=%HERE%web
set TRINITY_CHAT_UI_DIR=%HERE%chat-ui
set TRINITY_NATIVE_EXEC=%HERE%native\Trinity.exe
set TRINITY_QT_BIN=%HERE%native
set TRINITY_APP_VERSION=%%VERSION%%
if "%TRINITY_STORAGE_ROOT%"=="" set TRINITY_STORAGE_ROOT=%LOCALAPPDATA%\TrinityAI\data
rem M13: consume a prepared update before booting (marker under TRINITY_STORAGE_ROOT).
powershell -NoProfile -ExecutionPolicy Bypass -File "%HERE%swap_pending.ps1"
echo Starting Trinity AI (api port %TRINITY_API_PORT%)...
start "Trinity AI" /D "%HERE%api" trinity-api.exe
timeout /t 4 /nobreak >nul
start "" http://127.0.0.1:%TRINITY_API_PORT%/
endlocal
'@
# Bake the version in as literal text so no batch variable expansion is
# involved (the .bat never defines a VERSION var).
$bat = $bat.Replace("%%VERSION%%", $Version)
Set-Content -Path (Join-Path $stage "Trinity.bat") -Value $bat -Encoding Ascii
# The swap script rides at the install root so the launcher can find it.
Copy-Item (Join-Path $PSScriptRoot "swap_pending.ps1") $stage -Force

# 5. End-to-end smoke of the assembled layout.
Write-Host "==> smoke"
& python (Join-Path $PSScriptRoot "smoke_bundle.py") $stage
if ($LASTEXITCODE -ne 0) { throw "distribution smoke failed" }

# 6. The portable zip IS the release artifact; keep installer + zip.
Write-Host "==> zip"
$zip = "$stage.zip"
if (Test-Path $zip) { Remove-Item -Force $zip }
Compress-Archive -Path $stage -DestinationPath $zip
Write-Host ("==> done: {0}" -f $zip)
