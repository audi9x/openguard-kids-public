param([switch]$AuthorizeUninstall, [Parameter(Mandatory=$true)][string]$AgentVersion)
$ErrorActionPreference = 'Stop'
if (-not $AuthorizeUninstall -or $AgentVersion -notmatch '^\d+\.\d+\.\d+$') { throw 'Explicit version-scoped uninstall authorization required.' }
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$preflightPath = Join-Path $projectRoot ('docs\testing\agent-'+$AgentVersion+'-uninstall-before-results.json')
$preflight = Get-Content -LiteralPath $preflightPath -Raw | ConvertFrom-Json
if (-not $preflight.passed -or $preflight.version -ne $AgentVersion) { throw 'Read-only uninstall preflight must pass first.' }
$resultPath = Join-Path $projectRoot ('docs\testing\agent-'+$AgentVersion+'-uninstall-execution-results.json')
if (Test-Path -LiteralPath $resultPath) { throw 'Previous evidence must be preserved.' }
$uninstallKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{6B70D1A5-BDA1-4CC7-972D-DC584CDB3B5F}_is1'
$registration = Get-ItemProperty -LiteralPath $uninstallKey
$expected = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'OpenGuardKids\unins000.exe'
if ($registration.DisplayVersion -ne $AgentVersion -or $registration.UninstallString.Trim('"') -ne $expected) { throw 'Registered application/version/path changed; no uninstaller invoked.' }
if (-not (Test-Path -LiteralPath $expected)) { throw 'Canonical uninstaller missing.' }
$enrollmentState = $null
try { $enrollmentState = Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\OpenGuardKids' -ErrorAction Stop }
catch [System.Management.Automation.ItemNotFoundException] { } # Only actual key absence is unpaired.
if ($null -ne $enrollmentState.ChildSid) { throw 'Enrollment changed; stop before unpaired regression.' }
$logPath = Join-Path $projectRoot ('.tmp\agent-'+$AgentVersion+'-uninstall.log')
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$result = [ordered]@{ checked_at=[DateTime]::UtcNow.ToString('o'); version=$AgentVersion;
    scope='Real registered normal uninstaller invoked directly; not a Windows Settings UI click';
    parent_elevated=$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator);
    explicit_runas_verb_used=$false; settings_ui_click='NOT VERIFIED'; passed=$false }
try {
    $arguments = '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG="' + $logPath + '"'
    $process = Start-Process -FilePath $expected -ArgumentList $arguments -PassThru
    $result.pid = $process.Id
    $process.WaitForExit()
    $result.exit_code = $process.ExitCode
    # Inno's first phase can exit before its second phase removes the files.
    # Observe only these exact app paths; never terminate unrelated processes.
    $installation = Split-Path -Parent $expected
    $expectedRemoved = @('unins000.exe','OpenGuardKids.exe','OpenGuardKidsAdmin.exe','OpenGuardKidsService.exe')
    $cleanupTimer = [Diagnostics.Stopwatch]::StartNew()
    do {
        $remaining = @($expectedRemoved | Where-Object { Test-Path -LiteralPath (Join-Path $installation $_) })
        if ($remaining.Count -eq 0 -or $cleanupTimer.Elapsed.TotalSeconds -ge 10) { break }
        Start-Sleep -Milliseconds 100
    } while ($true)
    $result.second_phase_file_cleanup_observed = $remaining.Count -eq 0
    $result.passed = $result.exit_code -eq 0 -and $result.second_phase_file_cleanup_observed
} catch {
    $result.error_type = $_.Exception.GetType().Name
    $result.message = 'Uninstall did not complete; preserve files and inspect the scoped private log.'
} finally { $result | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $resultPath -Encoding utf8 }
$result | ConvertTo-Json -Compress
if (-not $result.passed) { exit 1 }
