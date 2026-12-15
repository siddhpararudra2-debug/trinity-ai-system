<#
.SYNOPSIS
    Starts Trinity: one Python API process that serves the chat UI at "/" and
    the Next.js static export under "/app", waits until both genuinely
    answer, opens the chat UI, and shuts the API down cleanly.

.DESCRIPTION
    Nothing here fakes readiness. The API is polled on /api/health, the chat
    UI on /, and the workspace on /app/projects; the browser only opens once
    all three return 200. If the process dies during startup its log is
    printed rather than the script waiting out the timeout on a port
    nothing is listening on.

    The Next export is built once (when frontend/out/index.html is missing)
    with TRINITY_STATIC_EXPORT=1. There is no separate Next server and no
    web port: the API is the only process, and its same-origin /api routes
    back both UIs.

    The native engine is optional. If Trinity.exe is found the six bridged
    consoles work; if it is not, the app still starts and those consoles say
    the backend is unavailable, which is the honest result. The vcpkg build is
    preferred because the plain build has no OpenCV, so the vision engine
    reports its capability as missing instead of loading images.

.PARAMETER ApiPort
    Port for the Python API and both UIs. Default 8000.

.PARAMETER ApiHost
    Bind address for the Python API. Default 127.0.0.1 (loopback; put a
    TLS-terminating reverse proxy in front for production). Readiness is
    always polled on 127.0.0.1 regardless of the bind address.

.PARAMETER NoBuild
    Skip the static export build even if frontend/out is missing. The launch
    then fails honestly rather than starting with a broken /app.

.PARAMETER NoBrowser
    Do not open a browser.

.EXAMPLE
    .\start.ps1
    .\start.ps1 -ApiPort 8100 -NoBrowser
#>
[CmdletBinding()]
param(
    [string]$ApiHost = '127.0.0.1',
    [int]$ApiPort = 8000,
    [switch]$NoBuild,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$runDir = Join-Path $root '.run'
$apiUrl = "http://127.0.0.1:$ApiPort"
$chatUrl = "$apiUrl/"
$frontend = Join-Path $root 'frontend'
$export = Join-Path $frontend 'out'
$chatUi = Join-Path $root 'chat-ui'

# Worker processes for uvicorn. Dev keeps 1; production sets 2+ via
# TRINITY_WEB_CONCURRENCY (records and artifacts live in SQLite with
# WAL, so state is shared across workers, not per-process).
$ApiWorkers = if ($env:TRINITY_WEB_CONCURRENCY) {
    [Math]::Max(1, [int]$env:TRINITY_WEB_CONCURRENCY)
} else { 1 }

function Write-Step($msg) { Write-Host "==> $msg" -ForegroundColor White }
function Write-Ok($msg) { Write-Host "    $msg" -ForegroundColor DarkGray }
function Write-Bad($msg) { Write-Host "    $msg" -ForegroundColor Red }
function Write-Warn($msg) { Write-Host "    $msg" -ForegroundColor Yellow }

function Stop-Child($proc, $label) {
    if (-not $proc -or $proc.HasExited) { return }
    # The whole tree: uvicorn can spawn children, and killing only the
    # parent leaves the port held.
    & taskkill /PID $proc.Id /T /F 2>&1 | Out-Null
    Write-Ok "stopped $label"
}

function Wait-Http($url, $label, $proc, $timeoutSec) {
    $deadline = (Get-Date).AddSeconds($timeoutSec)
    while ((Get-Date) -lt $deadline) {
        if ($proc.HasExited) { return $false }
        try {
            $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
            if ($r.StatusCode -eq 200) { return $true }
        } catch {
            # Not up yet, or still starting. Keep waiting.
        }
        Start-Sleep -Milliseconds 400
    }
    return $false
}

function Show-Tail($path, $lines) {
    if (-not (Test-Path $path)) { return }
    Write-Bad "--- last $lines lines of $path ---"
    Get-Content $path -Tail $lines | ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray }
}

function Find-QtBin {
    <#
        Trinity.exe links Qt6Core but ships no Qt DLLs next to itself, so
        without the Qt bin directory on PATH it cannot start at all. An
        explicit override wins; otherwise use whatever is already on PATH,
        then fall back to the usual C:\Qt install layout.
    #>
    if ($env:TRINITY_QT_BIN -and (Test-Path (Join-Path $env:TRINITY_QT_BIN 'Qt6Core.dll'))) {
        return $env:TRINITY_QT_BIN
    }
    foreach ($dir in ($env:Path -split ';')) {
        if ($dir -and (Test-Path (Join-Path $dir 'Qt6Core.dll'))) { return $null }
    }
    if (Test-Path 'C:\Qt') {
        $hit = Get-ChildItem -Path 'C:\Qt' -Directory -ErrorAction SilentlyContinue |
            ForEach-Object { Get-ChildItem -Path $_.FullName -Directory -ErrorAction SilentlyContinue } |
            ForEach-Object { Join-Path $_.FullName 'bin' } |
            Where-Object { Test-Path (Join-Path $_ 'Qt6Core.dll') } |
            Select-Object -First 1
        if ($hit) { return $hit }
    }
    return $null
}

# --------------------------------------------------------------------------
Write-Step "Trinity"

New-Item -ItemType Directory -Force -Path $runDir | Out-Null
$apiLog = Join-Path $runDir 'api.log'
Remove-Item $apiLog, (Join-Path $runDir 'api.err.log') -ErrorAction SilentlyContinue

# --- prerequisites
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Bad "'python' is not on PATH. Install it and run this again."
    exit 1
}
if (-not (Test-Path (Join-Path $chatUi 'chatbot.ui.html'))) {
    Write-Bad "chat ui missing at $chatUi"
    exit 1
}

$needBuild = -not (Test-Path (Join-Path $export 'index.html'))
if ($needBuild -and $NoBuild) {
    Write-Bad "frontend/out is missing and -NoBuild was given; cannot serve /app"
    exit 1
}
if ($needBuild) {
    foreach ($cmd in @('node', 'npm')) {
        if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
            Write-Bad "'$cmd' is not on PATH and the /app export must be built."
            exit 1
        }
    }
}

# --- native engine, if one was built
$native = $null
$buildDir = Join-Path $root 'app\native\build'
if (Test-Path $buildDir) {
    $native = Get-ChildItem -Path $buildDir -Filter 'Trinity.exe' -Recurse -ErrorAction SilentlyContinue |
        Sort-Object @{ Expression = { if ($_.FullName -match 'vcpkg') { 0 } else { 1 } } },
                         @{ Expression = { $_.FullName.Length } } |
        Select-Object -First 1
}
if ($native) {
    $env:TRINITY_NATIVE_EXEC = $native.FullName
    $kind = if ($native.FullName -match 'vcpkg') { 'OpenCV build' } else { 'plain build, no OpenCV' }
    Write-Ok "native: $($native.FullName) ($kind)"

    $qtBin = Find-QtBin
    if ($qtBin) {
        $env:Path = "$qtBin;$env:Path"
        Write-Ok "qt:     $qtBin"
    }
    else {
        Write-Warn 'qt:     Qt6Core.dll not found; the native engine will not start.'
        Write-Ok 'set TRINITY_QT_BIN to the directory holding it'
    }
} else {
    Write-Warn 'native: no Trinity.exe under app/native/build'
    Write-Ok 'the six bridged consoles will report the backend unavailable'
}

# --- one API process serves both UIs
$env:TRINITY_CHAT_UI_DIR = $chatUi
$env:TRINITY_UI_DIR = $export
$env:TRINITY_STORAGE_ROOT = Join-Path $root 'data'
Write-Ok "chat ui:   $chatUi  (mounted at /)"
Write-Ok "workspace: $export  (mounted at /app)"

if ($needBuild) {
    Write-Step 'building frontend export (first run only, takes a minute)'
    if (-not (Test-Path (Join-Path $frontend 'node_modules'))) {
        Write-Step 'installing frontend dependencies (first run only)'
        Push-Location $frontend
        try { & npm.cmd ci 2>&1 | Out-Null } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) {
            Write-Bad 'npm ci failed; cannot build the /app export'
            exit 1
        }
    }
    Push-Location $frontend
    try {
        $env:TRINITY_STATIC_EXPORT = '1'
        $env:NEXT_PUBLIC_TRINITY_API_URL = '/api'
        & npm.cmd run build 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Bad 'frontend build failed; run `npm run build` in frontend/ to see why'
            exit 1
        }
    } finally {
        $env:TRINITY_STATIC_EXPORT = $null
        $env:NEXT_PUBLIC_TRINITY_API_URL = $null
        Pop-Location
    }
    if (-not (Test-Path (Join-Path $export 'index.html'))) {
        Write-Bad 'frontend build produced no frontend/out/index.html'
        exit 1
    }
}

# --- free the API port first, or uvicorn fails with an opaque "address in use"
$busy = Get-NetTCPConnection -LocalPort $ApiPort -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    Write-Warn "port $ApiPort is already in use; stopping whatever holds it"
    $busy | Select-Object -ExpandProperty OwningProcess -Unique |
        ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
}

# --- api
Write-Step "starting api ($ApiWorkers worker(s), host $ApiHost)"
$api = Start-Process -FilePath 'python' `
    -ArgumentList @('-m', 'uvicorn', 'src.main:app', '--host', $ApiHost, `
        '--port', "$ApiPort", '--workers', "$ApiWorkers", `
        '--proxy-headers', '--forwarded-allow-ips', '127.0.0.1') `
    -WorkingDirectory $root -PassThru -NoNewWindow `
    -RedirectStandardOutput $apiLog -RedirectStandardError (Join-Path $runDir 'api.err.log')

# --- readiness: the API, the chat UI, and a real workspace page
Write-Step 'waiting for the API and both UIs to answer'
$apiUp = Wait-Http "$apiUrl/api/health" 'api' $api 90
$chatUp = Wait-Http $chatUrl 'chat' $api 30
$workspaceUp = Wait-Http "$apiUrl/app/projects" 'workspace' $api 30

if (-not $apiUp) {
    Write-Bad "api never became healthy at $apiUrl/api/health"
    Show-Tail (Join-Path $runDir 'api.err.log') 25
    Stop-Child $api 'api'
    exit 1
}
if (-not $chatUp) {
    Write-Bad "chat UI never answered at $chatUrl"
    Show-Tail (Join-Path $runDir 'api.err.log') 25
    Stop-Child $api 'api'
    exit 1
}
if (-not $workspaceUp) {
    Write-Bad "workspace never answered at $apiUrl/app/projects"
    Show-Tail (Join-Path $runDir 'api.err.log') 25
    Stop-Child $api 'api'
    exit 1
}

Write-Ok "chat      $chatUrl  (200 ok)"
Write-Ok "workspace $apiUrl/app/projects  (200 ok)"
Write-Ok "logs      $runDir"

# A 200 from /api/health says the process is up, not that any engine works.
# Every engine is native, so if the bridge is unreachable the app is a dead
# shell -- check for real and say so rather than reporting success.
$bridgeOk = $false
if ($native) {
    try {
        $probeBody = @{
            engine = 'research'
            operation = 'search'
            parameters = @{ query = 'startup probe' }
        } | ConvertTo-Json -Depth 5
        $probe = Invoke-RestMethod -Uri "$apiUrl/api/execute" -Method Post `
            -Body $probeBody -ContentType 'application/json' -TimeoutSec 30
        if ($probe.success) {
            Write-Ok 'engine:  native bridge answered a real call'
            $bridgeOk = $true
        }
        else {
            Write-Warn "engine:  native bridge refused the probe -- $($probe.errors[0].message)"
        }
    }
    catch {
        Write-Warn "engine:  native bridge probe failed -- $($_.Exception.Message)"
    }
    if (-not $bridgeOk) {
        Write-Ok 'every engine is native; the consoles will report unavailable'
        Write-Ok "see $runDir\api.log"
    }
}

if (-not $NoBrowser) {
    Start-Process $chatUrl | Out-Null
    Write-Ok "opened $chatUrl"
}

Write-Step 'running. Ctrl+C to stop the API.'
Write-Ok 'this window must stay open'

try {
    while (-not $api.HasExited) {
        Start-Sleep -Milliseconds 500
    }
    Write-Bad "api exited with code $($api.ExitCode)"
    Show-Tail (Join-Path $runDir 'api.err.log') 25
}
finally {
    Write-Step 'shutting down'
    Stop-Child $api 'api'
    Write-Ok 'stopped'
}
