param(
    [Parameter(Mandatory=$true)][ValidateSet('Install','Uninstall')][string]$Action,
    [ValidatePattern('^\d+\.\d+\.\d+$')][string]$AgentVersion,
    [string]$ReceiptPath,
    [string]$ExpectedSha256,
    [string]$InstallerPath
)

# Invoke this script explicitly from an elevated terminal on the authorized lab.
# Setup starts the Service and changes adapter DNS. Run only on a Windows lab
# explicitly authorized for both. This harness creates no users or enrollments.
$ErrorActionPreference = 'Stop'
$agentRoot = Split-Path -Parent $PSScriptRoot
$workspaceRoot = Split-Path -Parent $agentRoot
if (-not $AgentVersion) {
    $AgentVersion = [string](Get-Content -LiteralPath (Join-Path $agentRoot 'release/public-config.json') -Raw | ConvertFrom-Json).version
    if ($AgentVersion -notmatch '^\d+\.\d+\.\d+$') { throw 'Public release version is invalid.' }
}
$releaseDirectory = Join-Path $agentRoot ('dist/'+$AgentVersion)
if (-not $InstallerPath) { $InstallerPath = Join-Path $releaseDirectory 'OpenGuardKids-Setup.exe' }
$installedDirectory = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'OpenGuardKids'
$dataDirectory = Join-Path ([Environment]::GetFolderPath('CommonApplicationData')) 'OpenGuardKids'
if (-not $ReceiptPath) { $ReceiptPath = Join-Path $workspaceRoot ('docs/testing/agent-'+$AgentVersion+'-installer-'+$Action.ToLowerInvariant()+'-results.json') }
$receiptAbsolute = [IO.Path]::GetFullPath($ReceiptPath)
if (-not $receiptAbsolute.StartsWith(([IO.Path]::GetFullPath($workspaceRoot)+[IO.Path]::DirectorySeparatorChar), [StringComparison]::OrdinalIgnoreCase)) { throw 'Receipt must remain inside the project workspace.' }
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'An elevated Administrator terminal is required for this explicit lab harness.' }
if (-not [Environment]::Is64BitOperatingSystem -or [Environment]::OSVersion.Version.Major -lt 10) { throw 'Windows 10/11 x64 is required.' }
$results = [Collections.Generic.List[object]]::new()
$snapshotPath = Join-Path $dataDirectory 'dns-adapters.json'
$originalDns = if (Test-Path -LiteralPath $snapshotPath) { Get-Content -LiteralPath $snapshotPath -Raw | ConvertFrom-Json }
$failure = $null
try {
    if ($Action -eq 'Install') {
        if (Test-Path -LiteralPath $installedDirectory) { throw 'Existing Agent installation was preserved; install lab phase refuses to overwrite it.' }
        if (Get-Service -Name OpenGuardKids -ErrorAction SilentlyContinue) { throw 'Existing service name was preserved.' }
        if (Test-Path -LiteralPath $dataDirectory) { throw 'Existing Agent data directory was preserved; review it before a clean lab install.' }
        $actualSha256 = (Get-FileHash -LiteralPath $installerPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($ExpectedSha256 -and $actualSha256 -ne $ExpectedSha256.ToLowerInvariant()) { throw 'Installer checksum differs from the explicitly reviewed build.' }
        $process = Start-Process -FilePath $installerPath -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/NOICONS','/SKIPLAUNCH=1',('/LOG="'+(Join-Path $workspaceRoot '.tmp/agent-install.log')+'"')) -PassThru -Wait -WindowStyle Hidden
        if ($process.ExitCode -ne 0) { throw ('Installer returned exit '+$process.ExitCode) }
        $results.Add(@{name='Installer process';passed=$true;exit_code=$process.ExitCode;sha256=$actualSha256})
        foreach ($file in @('OpenGuardKids.exe','OpenGuardKidsAdmin.exe','OpenGuardKidsService.exe','public-config.json','frontend/index.html','unins000.exe')) {
            if (-not (Test-Path -LiteralPath (Join-Path $installedDirectory $file))) { throw ('Installed file missing: '+$file) }
        }
        $results.Add(@{name='Installed frozen components, frontend and uninstaller';passed=$true})
        $installedVersion = (Get-Content -LiteralPath (Join-Path $installedDirectory 'public-config.json') -Raw | ConvertFrom-Json).version
        if ($installedVersion -ne $AgentVersion) { throw 'Installed version differs from explicitly selected release.' }
        $results.Add(@{name='Installed release version';passed=$true;version=$installedVersion})
        $service = Get-CimInstance Win32_Service -Filter "Name='OpenGuardKids'"
        if ($service.StartName -ne 'LocalSystem' -or $service.StartMode -ne 'Auto') { throw 'Service must run under LocalSystem with automatic startup.' }
        if ($service.State -ne 'Running') { throw 'Service must run the forwarding proxy before pairing.' }
        $results.Add(@{name='SCM LocalSystem automatic, running';passed=$true;state=$service.State;start_mode=$service.StartMode;account=$service.StartName})
        $setupReceipt = Get-Content -LiteralPath (Join-Path $dataDirectory 'installer-status.json') -Raw | ConvertFrom-Json
        if (-not $setupReceipt.passed -or $setupReceipt.operation -ne 'post-install' -or $setupReceipt.result.paired -or -not $setupReceipt.result.dns_system_verified -or $setupReceipt.result.dns_state -ne 'forwarding' -or -not (Test-Path -LiteralPath $snapshotPath)) { throw 'Setup did not verify the unpaired DNS forwarding route and saved original DNS.' }
        $results.Add(@{name='Installer verified the Windows DNS path in unpaired forwarding mode';passed=$true})
        $recovery = & sc.exe qfailure OpenGuardKids 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0 -or $recovery -notmatch '\b1000\b' -or $recovery -notmatch '\b10000\b' -or $recovery -notmatch '\b30000\b') { throw 'SCM recovery sequence was not configured.' }
        $results.Add(@{name='SCM restart recovery 1/10/30 seconds';passed=$true})
        $acl = Get-Acl -LiteralPath $dataDirectory
        $allowed = @('S-1-5-18','S-1-5-32-544')
        $writeMask = [Security.AccessControl.FileSystemRights]::Write -bor [Security.AccessControl.FileSystemRights]::Delete -bor [Security.AccessControl.FileSystemRights]::ChangePermissions -bor [Security.AccessControl.FileSystemRights]::TakeOwnership
        foreach ($entry in $acl.Access) {
            $sid = $entry.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
            if ($entry.AccessControlType -eq 'Allow' -and ($entry.FileSystemRights -band $writeMask) -ne 0 -and $sid -notin $allowed) { throw 'A non-system/non-admin SID can modify Agent data.' }
        }
        if (-not $acl.AreAccessRulesProtected) { throw 'Agent data ACL inheritance is still enabled.' }
        if (-not (Test-Path -LiteralPath (Join-Path $dataDirectory 'cache-key.dpapi')) -or -not (Test-Path -LiteralPath (Join-Path $dataDirectory 'cache.sqlite3'))) { throw 'Protected cache/DPAPI key missing.' }
        $results.Add(@{name='Protected ProgramData ACL and initialized DPAPI/SQLite';passed=$true})
        $registryStartup = Get-ItemPropertyValue -LiteralPath 'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Run' -Name OpenGuardKids
        if (-not $registryStartup.Contains('OpenGuardKids.exe') -or -not $registryStartup.Contains('--autostart')) { throw 'Visible companion logon startup is missing.' }
        $results.Add(@{name='Visible companion configured at interactive logon';passed=$true})
        $output = & (Join-Path $installedDirectory 'OpenGuardKidsAdmin.exe') diagnostics
        if ($LASTEXITCODE -ne 0) { throw 'Installed frozen diagnostics failed.' }
        $diagnostics = $output | ConvertFrom-Json
        if (-not $diagnostics.frozen -or -not $diagnostics.public_config_valid -or -not $diagnostics.frontend_present) { throw 'Installed binary cannot locate bundled public configuration/frontend.' }
        $results.Add(@{name='Installed executable diagnostics';passed=$true;evidence=$diagnostics})
    } else {
        $uninstaller = Join-Path $installedDirectory 'unins000.exe'
        if (-not (Test-Path -LiteralPath $uninstaller)) { throw 'No reviewed Agent uninstaller exists.' }
        $process = Start-Process -FilePath $uninstaller -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',('/LOG="'+(Join-Path $workspaceRoot '.tmp/agent-uninstall.log')+'"')) -PassThru -Wait -WindowStyle Hidden
        if ($process.ExitCode -ne 0) { throw ('Uninstaller returned exit '+$process.ExitCode) }
        $deadline = (Get-Date).AddSeconds(30)
        while ((Test-Path -LiteralPath (Join-Path $installedDirectory 'OpenGuardKidsAdmin.exe')) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 250 }
        if (Get-Service -Name OpenGuardKids -ErrorAction SilentlyContinue) { throw 'Agent service still exists after removal.' }
        if (Get-ScheduledTask -TaskName OpenGuardKidsVisibleTray -ErrorAction SilentlyContinue) { throw 'Agent Tray task still exists after removal.' }
        foreach ($name in @('config.json','cache-key.dpapi','cache.sqlite3')) { if(Test-Path -LiteralPath (Join-Path $dataDirectory $name)) { throw ('Agent credential/cache file remains: '+$name) } }
        if (Test-Path -LiteralPath (Join-Path $dataDirectory 'dns-adapters.json')) { throw 'DNS rollback snapshot remains; restore was not confirmed.' }
        if (Test-Path -LiteralPath (Join-Path $installedDirectory 'OpenGuardKids.exe')) { throw 'Installed executable still remains.' }
        $remainingStartup = Get-ItemProperty -LiteralPath 'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Run' -ErrorAction SilentlyContinue
        if ($remainingStartup.PSObject.Properties.Name -contains 'OpenGuardKids') { throw 'Agent logon startup value remains after uninstall.' }
        $remainingApplication = Get-ItemProperty -LiteralPath 'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\OpenGuardKids' -ErrorAction SilentlyContinue
        if (($remainingApplication.PSObject.Properties.Name -contains 'ChildSid') -or ($remainingApplication.PSObject.Properties.Name -contains 'InstallPath')) { throw 'Agent enrollment/install registry markers remain after uninstall.' }
        $results.Add(@{name='Uninstaller process, service/task removal and local credential cleanup';passed=$true;exit_code=$process.ExitCode})
        $results.Add(@{name='Agent logon/enrollment/install registry values removed';passed=$true})
        if ($originalDns) {
            foreach ($entry in $originalDns) {
                $adapter = Get-NetAdapter -IncludeHidden | Where-Object { [string]$_.InterfaceGuid -eq [string]$entry.InterfaceGuid }
                if (-not $adapter) { throw 'Cannot verify an original DNS adapter after removal.' }
                $family = if ($entry.AddressFamily -eq 2) { 'IPv4' } else { 'IPv6' }
                $row = Get-DnsClientServerAddress -InterfaceIndex $adapter.InterfaceIndex -AddressFamily $family
                if ($row.ServerAddresses -contains '127.0.0.1' -or $row.ServerAddresses -contains '::1') { throw 'An Agent-owned DNS binding still points to loopback.' }
            }
            $results.Add(@{name='Saved adapters no longer point to the Agent proxy';passed=$true})
        }
    }
} catch {
    $failure = $_.Exception.Message
    $results.Add(@{name='Installer lab phase';passed=$false;error=$failure})
} finally {
    $receipt = @{checked_at=(Get-Date).ToUniversalTime().ToString('o');action=$Action;version=$AgentVersion;scope='Explicit authorized Windows host lab. Clean install/uninstall including DNS setup/restoration. Does not verify browser blocking, enrollment, app blocking or Windows lock.';results=$results.ToArray();passed=($null -eq $failure);code_signing='unsigned'}
    $receipt | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $receiptAbsolute -Encoding UTF8
}
if ($failure) { throw $failure }
Write-Output ('PASS installer lab '+$Action+'; receipt saved inside docs/testing.')
