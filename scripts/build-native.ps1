#requires -Version 5.1
<#
.SYNOPSIS
    Clean Release build of the native Trinity.exe and native unit tests.

.DESCRIPTION
    Builds from a fresh temp copy of the repository with no build caches and
    no vcpkg_installed directory, using the CMake vcpkg manifest. The Release
    binaries are then copied to app/native/build/release-vcpkg/Release, which
    is the path desktop.py discovers ("vcpkg leg first"). The complete output
    is appended to build-logs/native-build.log.

    Idempotent: each run deletes the whole temp tree and replaces the deploy
    directory contents. Nothing in the source tree is modified.

    The build fails loudly if CMake, Qt 6, vcpkg, configure, compile, the
    native unit tests, or the --selftest probe fail. It never disables a
    target to get a green result.

.PARAMETER RepoRoot
    Repository root. Defaults to the parent directory of this script.

.PARAMETER VcpkgRoot
    vcpkg checkout containing scripts/buildsystems/vcpkg.cmake. Defaults to
    $env:VCPKG_ROOT, then C:\Users\<user>\vcpkg, then C:\vcpkg.

.PARAMETER QtRoot
    Qt 6 kit directory containing lib/cmake/Qt6. Defaults to
    $env:TRINITY_QT_ROOT, then C:\Qt\6.8.3\msvc2022_64.

.PARAMETER TempRoot
    Parent for the clean build copy. Defaults to
    $env:TEMP\opencode\trinity-native-clean.

.PARAMETER DeployDir
    Where the Release binaries are copied. Defaults to
    <RepoRoot>\app\native\build\release-vcpkg\Release.

.PARAMETER SkipTests
    Skip ctest and --selftest. The compile itself still has to succeed.

.PARAMETER KeepTemp
    Keep the temp build tree after a successful run.

.EXAMPLE
    .\scripts\build-native.ps1

.EXAMPLE
    .\scripts\build-native.ps1 -VcpkgRoot C:\vcpkg -QtRoot C:\Qt\6.8.3\msvc2022_64 -KeepTemp
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$VcpkgRoot = "",
    [string]$QtRoot = "",
    [string]$TempRoot = "",
    [string]$DeployDir = "",
    [switch]$SkipTests,
    [switch]$KeepTemp
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Write-Step([string]$Text) {
    Write-Host "==> $Text"
    Add-Content -LiteralPath $script:LogPath -Value "==> $Text" -Encoding utf8
}

function Write-Note([string]$Text) {
    Write-Host "    $Text"
    Add-Content -LiteralPath $script:LogPath -Value "    $Text" -Encoding utf8
}

function Fail([string]$Text) {
    Add-Content -LiteralPath $script:LogPath -Value "ERROR: $Text" -Encoding utf8
    throw $Text
}

function Invoke-Logged {
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory
    )
    Write-Step $Label
    Push-Location -LiteralPath $WorkingDirectory
    try {
        & $Arguments[0] @($Arguments | Select-Object -Skip 1) 2>&1 | ForEach-Object {
            # Tee-Object cannot write UTF-8 in Windows PowerShell 5.1, and a
            # mixed-encoding log is unreadable. Write every line explicitly.
            $line = [string]$_
            Write-Host $line
            Add-Content -LiteralPath $script:LogPath -Value $line -Encoding utf8
        }
        $code = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
    if ($code -ne 0) {
        Fail "$Label failed with exit code $code (see $script:LogPath)"
    }
}

function Invoke-Robocopy {
    param(
        [Parameter(Mandatory = $true)][string]$Source,
        [Parameter(Mandatory = $true)][string]$Destination,
        [Parameter(Mandatory = $true)][string[]]$Extra
    )
    # Robocopy returns 0-7 on success; 8+ is a real failure.
    $args = @($Source, $Destination, "/E", "/R:1", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP") + $Extra
    & robocopy @args 2>&1 | ForEach-Object {
        $line = [string]$_
        Write-Host $line
        Add-Content -LiteralPath $script:LogPath -Value $line -Encoding utf8
    }
    $code = $LASTEXITCODE
    if ($code -ge 8) {
        Fail "robocopy $Source -> $Destination failed with exit code $code"
    }
}

# ---------------------------------------------------------------- resolve paths

if (-not (Test-Path -LiteralPath $RepoRoot)) {
    throw "RepoRoot does not exist: $RepoRoot"
}
$RepoRoot = (Resolve-Path -LiteralPath $RepoRoot).Path
$script:LogPath = Join-Path $RepoRoot "build-logs\native-build.log"
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $script:LogPath) | Out-Null
Set-Content -LiteralPath $script:LogPath -Value "=== native clean build $(Get-Date -Format o) ===" -Encoding utf8
Add-Content -LiteralPath $script:LogPath -Value "repo: $RepoRoot" -Encoding utf8

$cmake = Get-Command cmake -ErrorAction SilentlyContinue
if (-not $cmake) {
    Fail "cmake is not on PATH; install CMake 3.24+ and retry"
}
Add-Content -LiteralPath $script:LogPath -Value "cmake: $($cmake.Source)" -Encoding utf8
Add-Content -LiteralPath $script:LogPath -Value "toolchain: $(& cmake --version | Select-Object -First 1)" -Encoding utf8

if (-not $VcpkgRoot) {
    if ($env:VCPKG_ROOT) {
        $VcpkgRoot = $env:VCPKG_ROOT
    }
    elseif (Test-Path -LiteralPath (Join-Path $env:USERPROFILE "vcpkg")) {
        $VcpkgRoot = Join-Path $env:USERPROFILE "vcpkg"
    }
    elseif (Test-Path -LiteralPath "C:\vcpkg") {
        $VcpkgRoot = "C:\vcpkg"
    }
}
if (-not $VcpkgRoot -or -not (Test-Path -LiteralPath (Join-Path $VcpkgRoot "scripts\buildsystems\vcpkg.cmake"))) {
    Fail "vcpkg not found. Pass -VcpkgRoot or set VCPKG_ROOT (expected scripts\buildsystems\vcpkg.cmake)."
}
$VcpkgRoot = (Resolve-Path -LiteralPath $VcpkgRoot).Path
Add-Content -LiteralPath $script:LogPath -Value "vcpkg: $VcpkgRoot" -Encoding utf8

if (-not $QtRoot) {
    if ($env:TRINITY_QT_ROOT) {
        $QtRoot = $env:TRINITY_QT_ROOT
    }
    elseif (Test-Path -LiteralPath "C:\Qt\6.8.3\msvc2022_64") {
        $QtRoot = "C:\Qt\6.8.3\msvc2022_64"
    }
    elseif (Test-Path -LiteralPath "C:\Qt") {
        $QtRoot = Get-ChildItem -LiteralPath "C:\Qt" -Directory |
            Sort-Object Name -Descending |
            ForEach-Object { Get-ChildItem -LiteralPath $_.FullName -Directory } |
            Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName "lib\cmake\Qt6") } |
            Select-Object -First 1 -ExpandProperty FullName
    }
}
if (-not $QtRoot -or -not (Test-Path -LiteralPath (Join-Path $QtRoot "lib\cmake\Qt6"))) {
    Fail "Qt 6 kit not found. Pass -QtRoot or set TRINITY_QT_ROOT (expected lib\cmake\Qt6)."
}
$QtRoot = (Resolve-Path -LiteralPath $QtRoot).Path
Add-Content -LiteralPath $script:LogPath -Value "qt: $QtRoot" -Encoding utf8

if (-not $TempRoot) {
    $TempRoot = Join-Path $env:TEMP "opencode\trinity-native-clean"
}
$TempRoot = [System.IO.Path]::GetFullPath($TempRoot)
$tempApp = Join-Path $TempRoot "app\native"
if (-not $DeployDir) {
    $DeployDir = Join-Path $RepoRoot "app\native\build\release-vcpkg\Release"
}
$DeployDir = [System.IO.Path]::GetFullPath($DeployDir)

# Never delete the repository if a user points TempRoot at it.
if ($TempRoot.TrimEnd('\') -eq $RepoRoot.TrimEnd('\')) {
    Fail "TempRoot must not be the repository root"
}

# ---------------------------------------------------------------- clean copy

if (Test-Path -LiteralPath $TempRoot) {
    Write-Step "removing previous temp tree: $TempRoot"
    Remove-Item -LiteralPath $TempRoot -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $TempRoot | Out-Null

Write-Step "copying source to clean temp tree"
$excludeDirs = @(
    ".git", "node_modules", ".next", "build", "vcpkg_installed",
    "__pycache__", ".pytest_cache", ".ruff_cache", ".run",
    "packaging", "data"
)
Invoke-Robocopy -Source $RepoRoot -Destination $TempRoot -Extra (@("/XD") + $excludeDirs + @("/XF", "build_macos.sh", "*.pyc"))

if (-not (Test-Path -LiteralPath (Join-Path $tempApp "CMakeLists.txt"))) {
    Fail "clean copy is missing app/native/CMakeLists.txt"
}

# ---------------------------------------------------------------- configure

$env:VCPKG_ROOT = $VcpkgRoot
$buildDir = Join-Path $tempApp "build"
$toolchain = (Join-Path $VcpkgRoot "scripts\buildsystems\vcpkg.cmake")
Invoke-Logged -Label "cmake configure (Visual Studio 17 2022 x64, Release)" -WorkingDirectory $tempApp -Arguments @(
    $cmake.Source,
    "-S", $tempApp,
    "-B", $buildDir,
    "-G", "Visual Studio 17 2022",
    "-A", "x64",
    "-DCMAKE_PREFIX_PATH=$QtRoot",
    "-DCMAKE_TOOLCHAIN_FILE=$toolchain",
    "-DTRINITY_WITH_QT=ON",
    "-DTRINITY_BUILD_TESTS=ON",
    "-DTRINITY_REQUIRE_OPENCV=ON"
)

# ---------------------------------------------------------------- build

Invoke-Logged -Label "cmake build Release" -WorkingDirectory $tempApp -Arguments @(
    $cmake.Source, "--build", $buildDir, "--config", "Release", "--parallel"
)

$releaseDir = Join-Path $buildDir "Release"
$exe = Join-Path $releaseDir "Trinity.exe"
$testsExe = Join-Path $releaseDir "trinity_tests.exe"
if (-not (Test-Path -LiteralPath $exe)) {
    Fail "build finished but $exe does not exist"
}

# ---------------------------------------------------------------- verify

if (-not $SkipTests) {
    Invoke-Logged -Label "ctest Release" -WorkingDirectory $tempApp -Arguments @(
        "ctest", "--test-dir", $buildDir, "-C", "Release", "--output-on-failure"
    )

    if (-not (Test-Path -LiteralPath $testsExe)) {
        Fail "TRINITY_BUILD_TESTS was ON but trinity_tests.exe was not produced"
    }

    Write-Step "Trinity.exe --selftest"
    $reportPath = Join-Path $TempRoot "selftest-report.txt"
    # The vcpkg build deploys OpenCV beside the exe but not Qt. A
    # GUI-subsystem binary resolves Qt through PATH only, so without this
    # the selftest dies with 0xC0000135 (DLL not found) even though the
    # compile and native unit tests passed. Keep the parent's PATH intact
    # so cmake/ctest keep working if this script is re-entered.
    $previousPath = $env:Path
    try {
        $env:Path = @($releaseDir, (Join-Path $QtRoot "bin"), $previousPath) -join ";"
        $proc = Start-Process -FilePath $exe -ArgumentList @("--selftest", "--report", $reportPath) -Wait -PassThru -NoNewWindow
    }
    finally {
        $env:Path = $previousPath
    }
    Add-Content -LiteralPath $script:LogPath -Value "selftest exit=$($proc.ExitCode)" -Encoding utf8
    if (Test-Path -LiteralPath $reportPath) {
        Get-Content -LiteralPath $reportPath | ForEach-Object {
            Add-Content -LiteralPath $script:LogPath -Value $_ -Encoding utf8
        }
    }
    if ($proc.ExitCode -ne 0) {
        Fail "Trinity.exe --selftest exited $($proc.ExitCode)"
    }
    if (-not (Test-Path -LiteralPath $reportPath)) {
        Fail "selftest did not write $reportPath"
    }
    $reportLines = @(Get-Content -LiteralPath $reportPath)
    $failedChecks = @($reportLines | Where-Object { $_.StartsWith("[FAIL]") })
    if ($failedChecks.Count -gt 0) {
        Fail "selftest report contains FAIL lines (see $reportPath)"
    }
    if ($reportLines[-1] -ne "[RESULT] PASS") {
        Fail "selftest report does not end with [RESULT] PASS (see $reportPath)"
    }
}

# ---------------------------------------------------------------- deploy

Write-Step "deploying binaries to $DeployDir"
New-Item -ItemType Directory -Force -Path $DeployDir | Out-Null
Get-ChildItem -LiteralPath $releaseDir -File | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $DeployDir $_.Name) -Force
}

$deployedExe = Join-Path $DeployDir "Trinity.exe"
if (-not (Test-Path -LiteralPath $deployedExe)) {
    Fail "deployment did not produce $deployedExe"
}

$size = (Get-Item -LiteralPath $deployedExe).Length
$hash = (Get-FileHash -LiteralPath $deployedExe -Algorithm SHA256).Hash
Add-Content -LiteralPath $script:LogPath -Value "deployed: $deployedExe ($size bytes, sha256 $hash)" -Encoding utf8

if ((Test-Path -LiteralPath $TempRoot) -and -not $KeepTemp) {
    Write-Step "removing temp tree"
    Remove-Item -LiteralPath $TempRoot -Recurse -Force
}

Write-Host ""
Write-Host "[PASS] native Release build and live checks"
Write-Host "       exe:    $deployedExe"
Write-Host "       sha256: $hash"
Write-Host "       log:    $script:LogPath"
