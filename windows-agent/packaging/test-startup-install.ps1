param([switch]$AuthorizeInstall, [Parameter(Mandatory=$true)][string]$AgentVersion,
      [Parameter(Mandatory=$true)][string]$ExpectedSha256, [string]$AttemptTag='')
$ErrorActionPreference = 'Stop'
if (-not $AuthorizeInstall -or $AgentVersion -notmatch '^\d+\.\d+\.\d+$' -or $ExpectedSha256 -notmatch '^[a-f0-9]{64}$') { throw 'Explicit version/hash-reviewed install authorization is required.' }
if ($AttemptTag -notmatch '^[a-z0-9-]*$') { throw 'Invalid attempt label.' }
$attemptSuffix = if ($AttemptTag) { '-'+$AttemptTag } else { '' }
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$installer = Join-Path $projectRoot ('windows-agent\dist\'+$AgentVersion+'\OpenGuardKids-Setup.exe')
if ((Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant() -ne $ExpectedSha256) { throw 'Reviewed candidate hash mismatch.' }
$enrollmentState = $null
try { $enrollmentState = Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\OpenGuardKids' -ErrorAction Stop }
catch [System.Management.Automation.ItemNotFoundException] { } # Denied/other errors must abort.
if ($null -ne $enrollmentState.ChildSid) { throw 'Enrollment is present; this no-enforcement test must be reviewed first.' }
$resultPath = Join-Path $projectRoot ('docs\testing\agent-'+$AgentVersion+'-install'+$attemptSuffix+'-results.json')
if (Test-Path -LiteralPath $resultPath) { throw 'Existing acceptance receipt must be preserved.' }
$logPath = Join-Path $projectRoot ('.tmp\agent-'+$AgentVersion+'-install-reviewed'+$attemptSuffix+'.log')
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$result = [ordered]@{ checked_at=[DateTime]::UtcNow.ToString('o'); version=$AgentVersion; scope='Actual unpaired install/upgrade; manifest UAC; SKIPLAUNCH keeps UI and Service off';
    parent_elevated=$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator); explicit_runas_verb_used=$false; sha256=$ExpectedSha256; passed=$false }
try {
    $installerArguments = '/SP- /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SKIPLAUNCH=1 /LOG="' + $logPath + '"'
    $setupProcess = Start-Process -FilePath $installer -ArgumentList $installerArguments -PassThru
    $result.pid = $setupProcess.Id
    $setupProcess.WaitForExit()
    $result.exit_code = $setupProcess.ExitCode
    $result.installed_version = (Get-Item -LiteralPath 'C:\Program Files\OpenGuardKids\OpenGuardKids.exe').VersionInfo.FileVersion
    $result.service_state = (Get-Service -Name OpenGuardKids).Status.ToString()
    $result.service_start = (Get-ItemProperty -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Services\OpenGuardKids').Start
    $result.passed = $result.exit_code -eq 0 -and $result.installed_version -in @($AgentVersion,($AgentVersion+'.0')) -and $result.service_state -eq 'Stopped'
} catch {
    $result.error_type = $_.Exception.GetType().Name
    $result.message = 'Installer did not complete; preserve existing install and inspect private log or Windows prompt.'
} finally { $result | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $resultPath -Encoding utf8 }
$result | ConvertTo-Json -Compress
if (-not $result.passed) { exit 1 }
