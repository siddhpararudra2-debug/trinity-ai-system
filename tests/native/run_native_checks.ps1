#requires -Version 5.1
<#
.SYNOPSIS
    Live-checks every native Trinity.exe entry point the backend can reach.

.DESCRIPTION
    Runs the real executable (never a mock) once per fixture under
    tests/native-fixtures/<engine>/, compares the observed JSON envelope with
    the recorded .expected.json, and prints PASS/FAIL per check and per engine.
    Evidence (resolved request, raw stdout/stderr, parsed response) is written
    to a scratch directory so a failure can be inspected without re-running.

    Checks that need a chain (PCB design, firmware project) thread objects
    forward through ${capture:...} tokens. Paths are made portable with
    ${fixture:...} tokens resolved against the fixture root.

    Exit code is 0 only when every check passes. A missing exe, missing
    fixture, crash, timeout, or mismatched field is a failure.

.PARAMETER ExePath
    Trinity.exe to run. Defaults to $env:TRINITY_NATIVE_EXEC, then
    <repo>/app/native/build/release-vcpkg/Release/Trinity.exe.

.PARAMETER FixtureRoot
    Fixture directory. Defaults to <repo>/tests/native-fixtures.

.PARAMETER EvidenceDir
    Where raw requests/responses are written. Defaults to
    $env:TEMP\opencode\trinity-native-checks and is recreated each run.

.PARAMETER QtBin
    Directory holding Qt6Core.dll. Defaults to $env:TRINITY_QT_BIN, an
    existing PATH entry with Qt6Core.dll, then the C:\Qt\<ver>\<kit>\bin
    layout. Trinity.exe links Qt but does not ship the DLLs beside itself.

.EXAMPLE
    .\tests\native\run_native_checks.ps1

.EXAMPLE
    .\tests\native\run_native_checks.ps1 -ExePath C:\build\Release\Trinity.exe -QtBin C:\Qt\6.8.3\msvc2022_64\bin
#>
[CmdletBinding()]
param(
    [string]$ExePath = "",
    [string]$FixtureRoot = "",
    [string]$EvidenceDir = "",
    [string]$QtBin = ""
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$script:RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

if (-not $FixtureRoot) {
    $FixtureRoot = Join-Path $script:RepoRoot "tests\native-fixtures"
}
if (-not (Test-Path -LiteralPath $FixtureRoot -PathType Container)) {
    Write-Host "[FAIL] fixture root not found: $FixtureRoot"
    exit 1
}
$script:FixtureRoot = (Resolve-Path -LiteralPath $FixtureRoot).Path

if (-not $ExePath) {
    if ($env:TRINITY_NATIVE_EXEC) {
        $ExePath = $env:TRINITY_NATIVE_EXEC
    }
    else {
        $ExePath = Join-Path $script:RepoRoot "app\native\build\release-vcpkg\Release\Trinity.exe"
    }
}
if (-not (Test-Path -LiteralPath $ExePath -PathType Leaf)) {
    Write-Host "[FAIL] Trinity.exe not found: $ExePath"
    Write-Host "       build it with scripts/build-native.ps1 or pass -ExePath"
    exit 1
}
$ExePath = (Resolve-Path -LiteralPath $ExePath).Path

function Find-QtBin {
    if ($QtBin) {
        if (Test-Path -LiteralPath (Join-Path $QtBin "Qt6Core.dll")) { return $QtBin }
        throw "QtBin does not contain Qt6Core.dll: $QtBin"
    }
    if ($env:TRINITY_QT_BIN -and (Test-Path -LiteralPath (Join-Path $env:TRINITY_QT_BIN "Qt6Core.dll"))) {
        return $env:TRINITY_QT_BIN
    }
    foreach ($entry in ($env:Path -split ';')) {
        if ($entry -and (Test-Path -LiteralPath (Join-Path $entry "Qt6Core.dll"))) {
            return $entry
        }
    }
    $qtRoot = "C:\Qt"
    if (Test-Path -LiteralPath $qtRoot) {
        foreach ($version in (Get-ChildItem -LiteralPath $qtRoot -Directory | Sort-Object Name -Descending)) {
            foreach ($kit in (Get-ChildItem -LiteralPath $version.FullName -Directory)) {
                $bin = Join-Path $kit.FullName "bin"
                if (Test-Path -LiteralPath (Join-Path $bin "Qt6Core.dll")) {
                    return $bin
                }
            }
        }
    }
    return ""
}
$script:QtBin = Find-QtBin

if (-not $EvidenceDir) {
    $EvidenceDir = Join-Path $env:TEMP "opencode\trinity-native-checks"
}
if (Test-Path -LiteralPath $EvidenceDir) {
    Remove-Item -LiteralPath $EvidenceDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $EvidenceDir | Out-Null
$script:EvidenceRoot = $EvidenceDir

Write-Host "exe:      $ExePath"
Write-Host "fixtures: $script:FixtureRoot"
Write-Host "evidence: $script:EvidenceRoot"
if ($script:QtBin) {
    Write-Host "qt:       $script:QtBin"
}
else {
    Write-Host "qt:       not found (set -QtBin or TRINITY_QT_BIN if startup fails)"
}
Write-Host ""

# ---------------------------------------------------------------- helpers

function Invoke-Trinity {
    param(
        [ValidateSet("exec", "daemon")][string]$Mode,
        [string[]]$Lines,
        [int]$TimeoutSec = 120
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $ExePath
    if ($Mode -eq "daemon") { $psi.Arguments = "--daemon" } else { $psi.Arguments = "--exec" }
    $psi.WorkingDirectory = $script:RepoRoot
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true

    $pathParts = @((Split-Path -Parent $ExePath))
    if ($script:QtBin) { $pathParts += $script:QtBin }
    $inherited = $psi.EnvironmentVariables["Path"]
    if ($inherited) { $pathParts += $inherited }
    $psi.EnvironmentVariables["Path"] = ($pathParts -join ";")

    $proc = [System.Diagnostics.Process]::Start($psi)
    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()
    foreach ($line in $Lines) {
        # LF only: the native getline strips '\n', not '\r', so a CRLF
        # "exit" becomes the op "exit\r" and the daemon answers it with a
        # JSON parse error instead of shutting down.
        $proc.StandardInput.Write($line + "`n")
    }
    $proc.StandardInput.Close()

    $exited = $proc.WaitForExit($TimeoutSec * 1000)
    if (-not $exited) {
        try { $proc.Kill() } catch { }
        try { [void]$proc.WaitForExit(5000) } catch { }
    }
    $exitCode = -1
    if ($exited) { $exitCode = $proc.ExitCode }
    $stdout = ""
    $stderr = ""
    try { $stdout = $stdoutTask.GetAwaiter().GetResult() } catch { }
    try { $stderr = $stderrTask.GetAwaiter().GetResult() } catch { }

    [pscustomobject]@{
        Exited   = $exited
        ExitCode = $exitCode
        Stdout   = $stdout
        Stderr   = $stderr
    }
}

function ConvertFrom-JsonLines {
    param([string]$Text)
    $objects = New-Object System.Collections.ArrayList
    foreach ($line in ($Text -split "`r?`n")) {
        $trimmed = $line.Trim()
        if (-not $trimmed.StartsWith("{")) { continue }
        try {
            $parsed = $trimmed | ConvertFrom-Json
            [void]$objects.Add($parsed)
        }
        catch {
            # Native logging noise is not a response envelope.
        }
    }
    return $objects.ToArray()
}

function Get-PathValue {
    param($Object, [string]$Path)
    $current = $Object
    foreach ($part in $Path.Split('.')) {
        if ($null -eq $current) { return $null }
        if ($current -is [System.Collections.IList]) {
            $index = 0
            if (-not [int]::TryParse($part, [ref]$index)) { return $null }
            if ($index -lt 0 -or $index -ge $current.Count) { return $null }
            $current = $current[$index]
            continue
        }
        if ($current -is [System.Management.Automation.PSCustomObject]) {
            $prop = $current.PSObject.Properties[$part]
            if ($null -eq $prop) { return $null }
            $current = $prop.Value
            continue
        }
        return $null
    }
    # PowerShell unwraps arrays returned from a function. Without the unary
    # comma an empty hit list becomes $null and a one-element list becomes
    # its scalar element, breaking length and containment checks.
    if ($current -is [System.Collections.IList]) { return , $current }
    return $current
}

function Test-JsonEqual {
    param($Actual, $Expected)
    if ($null -eq $Expected) { return ($null -eq $Actual) }
    if ($Expected -is [bool]) { return (($Actual -is [bool]) -and ($Actual -eq $Expected)) }
    if ($Expected -is [string]) { return (($Actual -is [string]) -and ($Actual -ceq $Expected)) }
    if ($Expected -is [ValueType]) {
        if ($null -eq $Actual -or $Actual -is [string] -or $Actual -is [bool]) { return $false }
        try { return ([double]$Actual -eq [double]$Expected) } catch { return $false }
    }
    try {
        $a = ConvertTo-Json -InputObject $Actual -Depth 100 -Compress
        $e = ConvertTo-Json -InputObject $Expected -Depth 100 -Compress
        return ($a -ceq $e)
    }
    catch {
        return $false
    }
}

function Format-JsonValue {
    param($Value)
    if ($null -eq $Value) { return "null" }
    try { return (ConvertTo-Json -InputObject $Value -Depth 100 -Compress) } catch { return [string]$Value }
}

function Resolve-Tokens {
    param($Value, [hashtable]$Captures)
    if ($null -eq $Value) { return $null }
    if ($Value -is [string]) {
        if ($Value -match '^\$\{capture:([A-Za-z0-9_]+)\}$') {
            $name = $Matches[1]
            if (-not $Captures.ContainsKey($name)) {
                throw "capture '$name' has not been produced by an earlier check"
            }
            return $Captures[$name]
        }
        if ($Value -match '^\$\{fixture:([^}]+)\}$') {
            return (Join-Path $script:FixtureRoot $Matches[1])
        }
        return $Value
    }
    if ($Value -is [System.Collections.IList]) {
        $items = New-Object System.Collections.ArrayList
        foreach ($item in $Value) {
            [void]$items.Add((Resolve-Tokens -Value $item -Captures $Captures))
        }
        return , $items.ToArray()
    }
    if ($Value -is [System.Management.Automation.PSCustomObject]) {
        $out = [ordered]@{}
        foreach ($prop in $Value.PSObject.Properties) {
            $out[$prop.Name] = Resolve-Tokens -Value $prop.Value -Captures $Captures
        }
        return [pscustomobject]$out
    }
    return $Value
}

function Test-Envelope {
    param(
        $Envelope,
        $Expected,
        [hashtable]$Captures
    )
    $problems = New-Object System.Collections.ArrayList
    $keys = @($Expected.PSObject.Properties.Name)

    if ($keys -contains "success") {
        if ($Envelope.success -ne $Expected.success) {
            [void]$problems.Add("success expected $($Expected.success), got $($Envelope.success)")
        }
    }
    if ($keys -contains "top") {
        foreach ($prop in $Expected.top.PSObject.Properties) {
            $actual = Get-PathValue -Object $Envelope -Path $prop.Name
            if (-not (Test-JsonEqual -Actual $actual -Expected $prop.Value)) {
                [void]$problems.Add("$($prop.Name) expected $(Format-JsonValue $prop.Value), got $(Format-JsonValue $actual)")
            }
        }
    }
    if ($keys -contains "error_codes") {
        $actualCodes = @($Envelope.errors | ForEach-Object { $_.code })
        $expectedCodes = @($Expected.error_codes)
        if (($actualCodes -join ",") -ne ($expectedCodes -join ",")) {
            [void]$problems.Add("error codes expected [$($expectedCodes -join ', ')], got [$($actualCodes -join ', ')]")
        }
    }
    if ($keys -contains "validation_status") {
        $actualStatus = $null
        if ($null -ne $Envelope.validation) { $actualStatus = $Envelope.validation.status }
        if ($actualStatus -ne $Expected.validation_status) {
            [void]$problems.Add("validation.status expected '$($Expected.validation_status)', got '$actualStatus'")
        }
    }
    if ($keys -contains "result") {
        foreach ($prop in $Expected.result.PSObject.Properties) {
            $actual = Get-PathValue -Object $Envelope.result -Path $prop.Name
            if (-not (Test-JsonEqual -Actual $actual -Expected $prop.Value)) {
                [void]$problems.Add("result.$($prop.Name) expected $(Format-JsonValue $prop.Value), got $(Format-JsonValue $actual)")
            }
        }
    }
    if ($keys -contains "result_contains") {
        foreach ($prop in $Expected.result_contains.PSObject.Properties) {
            $actual = Get-PathValue -Object $Envelope.result -Path $prop.Name
            $actualItems = @($actual)
            # A scalar expectation checks one membership; an array
            # expectation checks every listed member (capability lists).
            $wanted = @($prop.Value)
            foreach ($item in $wanted) {
                if (-not ($actualItems -ccontains $item)) {
                    [void]$problems.Add("result.$($prop.Name) does not contain $(Format-JsonValue $item)")
                }
            }
        }
    }
    if ($keys -contains "result_lengths") {
        foreach ($prop in $Expected.result_lengths.PSObject.Properties) {
            $actual = Get-PathValue -Object $Envelope.result -Path $prop.Name
            $count = -1
            if ($null -ne $actual) {
                if ($actual -is [string]) { $count = $actual.Length }
                elseif ($actual -is [System.Collections.IList]) { $count = $actual.Count }
                else { $count = -2 }
            }
            if ($count -ne [int]$prop.Value) {
                [void]$problems.Add("result.$($prop.Name) length expected $($prop.Value), got $count")
            }
        }
    }
    if ($keys -contains "approx") {
        foreach ($prop in $Expected.approx.PSObject.Properties) {
            $actual = Get-PathValue -Object $Envelope.result -Path $prop.Name
            $expectedNumber = [double]$prop.Value
            $ok = $false
            if ($null -ne $actual -and -not ($actual -is [string]) -and -not ($actual -is [bool])) {
                $diff = [math]::Abs([double]$actual - $expectedNumber)
                $tolerance = 1e-6 * [math]::Max(1.0, [math]::Abs($expectedNumber))
                $ok = ($diff -le $tolerance)
            }
            if (-not $ok) {
                [void]$problems.Add("result.$($prop.Name) expected approximately $expectedNumber, got $(Format-JsonValue $actual)")
            }
        }
    }
    if ($keys -contains "pending_types") {
        $actualTypes = @($Envelope.pending_artifacts | ForEach-Object { $_.type })
        $expectedTypes = @($Expected.pending_types)
        if (($actualTypes -join ",") -ne ($expectedTypes -join ",")) {
            [void]$problems.Add("pending artifact types expected [$($expectedTypes -join ', ')], got [$($actualTypes -join ', ')]")
        }
    }
    if ($keys -contains "pending_files_exist") {
        foreach ($artifact in @($Envelope.pending_artifacts)) {
            $path = $artifact.path
            if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
                [void]$problems.Add("pending artifact missing on disk: $path")
            }
            elseif ((Get-Item -LiteralPath $path).Length -le 0) {
                [void]$problems.Add("pending artifact is empty: $path")
            }
        }
    }
    return $problems.ToArray()
}

function Add-Capture {
    param($Envelope, $Expected, [hashtable]$Captures)
    if (-not ($Expected.PSObject.Properties.Name -contains "capture")) { return }
    foreach ($prop in $Expected.capture.PSObject.Properties) {
        $value = Get-PathValue -Object $Envelope.result -Path $prop.Value
        if ($null -eq $value) {
            throw "capture '$($prop.Name)' points at missing result.$($prop.Value)"
        }
        $Captures[$prop.Name] = $value
    }
}

# ---------------------------------------------------------------- run

$engineOrder = @("core", "cad", "pcb", "firmware", "vision", "simulation", "robotics", "research")
$totalChecks = 0
$totalPassed = 0
$failedEngines = New-Object System.Collections.ArrayList

foreach ($engine in $engineOrder) {
    $engineDir = Join-Path $script:FixtureRoot $engine
    if (-not (Test-Path -LiteralPath $engineDir -PathType Container)) {
        Write-Host "[FAIL] $engine (no fixture directory)"
        [void]$failedEngines.Add($engine)
        continue
    }
    $requestFiles = @(Get-ChildItem -LiteralPath $engineDir -Filter "*.request.json" | Sort-Object Name)
    if ($requestFiles.Count -eq 0) {
        Write-Host "[FAIL] $engine (no request fixtures)"
        [void]$failedEngines.Add($engine)
        continue
    }

    $captures = @{}
    $engineChecks = 0
    $enginePassed = 0
    $evidenceDir = Join-Path $script:EvidenceRoot $engine
    New-Item -ItemType Directory -Force -Path $evidenceDir | Out-Null

    foreach ($requestFile in $requestFiles) {
        $totalChecks++
        $engineChecks++
        $name = $requestFile.Name -replace '\.request\.json$', ''
        $display = $name -replace '^\d+_', ''
        $label = "$engine/$display"
        $expectedFile = Join-Path $engineDir ($name + ".expected.json")
        if (-not (Test-Path -LiteralPath $expectedFile -PathType Leaf)) {
            Write-Host "[FAIL] $label (missing $(Split-Path -Leaf $expectedFile))"
            continue
        }

        try {
            $request = Get-Content -LiteralPath $requestFile.FullName -Raw | ConvertFrom-Json
            $expected = Get-Content -LiteralPath $expectedFile -Raw | ConvertFrom-Json

            $isDaemon = $request -is [System.Collections.IList]
            if ($isDaemon) {
                $resolvedRequests = @()
                foreach ($one in @($request)) {
                    $resolvedRequests += , (Resolve-Tokens -Value $one -Captures $captures)
                }
                $lines = @($resolvedRequests | ForEach-Object {
                        ConvertTo-Json -InputObject $_ -Depth 100 -Compress
                    })
                $lines += "exit"
                $requestText = ($lines -join "`n")
                $run = Invoke-Trinity -Mode "daemon" -Lines $lines
            }
            else {
                $resolved = Resolve-Tokens -Value $request -Captures $captures
                $line = ConvertTo-Json -InputObject $resolved -Depth 100 -Compress
                $requestText = $line
                $run = Invoke-Trinity -Mode "exec" -Lines @($line)
            }

            $responseFile = Join-Path $evidenceDir ($name + ".response.json")
            $stdoutFile = Join-Path $evidenceDir ($name + ".stdout.txt")
            $stderrFile = Join-Path $evidenceDir ($name + ".stderr.txt")
            Set-Content -LiteralPath (Join-Path $evidenceDir ($name + ".request.resolved.json")) -Value $requestText -Encoding utf8
            Set-Content -LiteralPath $stdoutFile -Value $run.Stdout -Encoding utf8
            Set-Content -LiteralPath $stderrFile -Value $run.Stderr -Encoding utf8

            if (-not $run.Exited) {
                Write-Host "[FAIL] $label (timed out after 120 s)"
                continue
            }

            $responses = @(ConvertFrom-JsonLines -Text $run.Stdout)
            $expectedEntries = @($expected)
            $needed = $expectedEntries.Count
            if ($responses.Count -lt $needed) {
                $stderrTail = ($run.Stderr -split "`r?`n" | Where-Object { $_ } | Select-Object -Last 3) -join " | "
                Write-Host "[FAIL] $label (expected $needed JSON response(s), got $($responses.Count); exit=$($run.ExitCode); stderr=$stderrTail)"
                continue
            }
            $observed = @($responses | Select-Object -Last $needed)
            Set-Content -LiteralPath $responseFile -Value (ConvertTo-Json -InputObject $observed -Depth 100) -Encoding utf8

            $isMatch = $true
            $firstProblems = @()
            for ($i = 0; $i -lt $expectedEntries.Count; $i++) {
                $entry = $expectedEntries[$i]
                $entryMatched = $false
                $attempts = if ($entry.PSObject.Properties.Name -contains "alternatives") { @($entry.alternatives) } else { @($entry) }
                foreach ($attempt in $attempts) {
                    $problems = @(Test-Envelope -Envelope $observed[$i] -Expected $attempt -Captures $captures)
                    if ($problems.Count -eq 0) {
                        $entryMatched = $true
                        $matchedExpected = $attempt
                        break
                    }
                    if ($firstProblems.Count -eq 0) { $firstProblems = $problems }
                }
                if (-not $entryMatched) {
                    $isMatch = $false
                    break
                }
            }

            if ($isMatch) {
                if ($expectedEntries.Count -eq 1) {
                    Add-Capture -Envelope $observed[0] -Expected $matchedExpected -Captures $captures
                }
                $enginePassed++
                $totalPassed++
                Write-Host "[PASS] $label"
            }
            else {
                $detail = ($firstProblems | Select-Object -First 3) -join "; "
                if (-not $detail) { $detail = "envelope did not match" }
                Write-Host "[FAIL] $label ($detail)"
            }
        }
        catch {
            Write-Host "[FAIL] $label ($($_.Exception.Message))"
        }
    }

    if ($enginePassed -eq $engineChecks) {
        Write-Host "[PASS] $engine ($enginePassed/$engineChecks checks)"
    }
    else {
        Write-Host "[FAIL] $engine ($enginePassed/$engineChecks checks)"
        [void]$failedEngines.Add($engine)
    }
    Write-Host ""
}

Write-Host "evidence: $script:EvidenceRoot"
if ($totalPassed -eq $totalChecks -and $failedEngines.Count -eq 0) {
    Write-Host "[PASS] native live checks: $totalPassed/$totalChecks"
    exit 0
}
Write-Host "[FAIL] native live checks: $totalPassed/$totalChecks (failed engines: $($failedEngines -join ', '))"
exit 1
