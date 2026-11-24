param([switch]$AuthorizeInstall)
$ErrorActionPreference = 'Stop'
if (-not $AuthorizeInstall) { throw 'Explicit installation authorization is required.' }
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$installer = Join-Path $projectRoot 'windows-agent\dist\0.1.3\OpenGuardKids-Setup.exe'
$expectedHash = '27d273a69c8bab36693bcbb2ad89b2d1a99fed2f158ca15c77475ca3da17bffa'
if ((Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expectedHash) { throw 'Reviewed candidate hash mismatch.' }
if ($null -ne (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\OpenGuardKids' -ErrorAction SilentlyContinue).ChildSid) { throw 'Enrollment is present; this no-enforcement install test must be reviewed first.' }
$resultPath = Join-Path $projectRoot 'docs\testing\agent-0.1.3-install-results.json'
if (Test-Path -LiteralPath $resultPath) { throw 'Existing acceptance receipt must be preserved.' }
$logPath = Join-Path $projectRoot '.tmp\agent013-install-reviewed.log'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$result = [ordered]@{ checked_at = [DateTime]::UtcNow.ToString('o'); scope = 'Actual unpaired installer upgrade, automatic manifest UAC; SKIPLAUNCH keeps UI/Service off';
    parent_elevated = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator); explicit_runas_verb_used = $false; sha256 = $expectedHash; passed = $false }
try {
    $installerArguments = '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SKIPLAUNCH=1 /LOG="' + $logPath + '"'
    # No -Verb RunAs: elevation must come from the installer's own manifest.
    $setupProcess = Start-Process -FilePath $installer -ArgumentList $installerArguments -PassThru
    $result.pid = $setupProcess.Id
    $setupProcess.WaitForExit()
    $result.exit_code = $setupProcess.ExitCode
    $result.installed_version = (Get-Item -LiteralPath 'C:\Program Files\OpenGuardKids\OpenGuardKids.exe').VersionInfo.FileVersion
    $result.service_state = (Get-Service -Name OpenGuardKids).Status.ToString()
    $result.service_start = (Get-ItemProperty -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Services\OpenGuardKids').Start
    $result.passed = $result.exit_code -eq 0 -and $result.installed_version -like '0.1.3*' -and $result.service_state -eq 'Stopped'
} catch {
    $result.error_type = $_.Exception.GetType().Name
    $result.message = 'Installer did not complete; keep existing installation and inspect the private setup log/Windows prompt.'
} finally {
    $result | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $resultPath -Encoding utf8
}
$result | ConvertTo-Json -Compress
if (-not $result.passed) { exit 1 }

