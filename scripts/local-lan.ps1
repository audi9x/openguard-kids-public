# Run with PowerShell 7. All services and volumes are scoped to openguard-lan.
[CmdletBinding()]
param(
    [ValidateSet('Start', 'Status', 'Stop')][string]$Action = 'Status',
    [string]$VmHostIp = '192.168.56.1',
    [string]$VmGuestIp = '192.168.56.10'
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$repo = (Get-Location).Path
$state = Join-Path $repo '.tmp/lan'
$cli = Join-Path $repo 'node_modules/.bin/supabase.cmd'
$project = 'openguard-lan'
$network = 'openguard-lan-loopback'
$parentUrl = 'https://127.0.0.1:8443'
$apiUrl = 'http://127.0.0.1:46321'
$pidFile = Join-Path $state 'gateway.pid'
$binder = Join-Path $PSScriptRoot 'local-lan-bind.mjs'
$env:SUPABASE_TELEMETRY_DISABLED = '1'

function Invoke-Checked {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$([IO.Path]::GetFileName($Executable)) failed (exit $LASTEXITCODE)." }
}

function Get-Gateway {
    if (!(Test-Path -LiteralPath $pidFile)) { return }
    $gatewayPid = (Get-Content -LiteralPath $pidFile -Raw).Trim()
    if ($gatewayPid -notmatch '^\d+$') { throw 'Invalid gateway PID file.' }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$gatewayPid"
    $gatewayScript = Join-Path $PSScriptRoot 'local-lan-gateway.mjs'
    if ($process.Name -eq 'node.exe' -and $process.CommandLine -like "*$gatewayScript*" -and $process.CommandLine -like "*$state*") {
        return $process
    }
}

function Protect-LocalDirectory {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    Invoke-Checked icacls.exe @($state, '/inheritance:r', '/grant:r', "*$($identity):(OI)(CI)F", '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F') | Out-Null
}

function Start-DockerEngine {
    & docker.exe info --format '{{.ServerVersion}}' *> $null
    if ($LASTEXITCODE -eq 0) { return }
    $desktop = Join-Path $env:ProgramFiles 'Docker/Docker/Docker Desktop.exe'
    if (!(Test-Path -LiteralPath $desktop)) { throw 'Docker Desktop is missing.' }
    if (!(Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $desktop -WindowStyle Hidden
    }
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        Start-Sleep -Seconds 2
        & docker.exe info --format '{{.ServerVersion}}' *> $null
        if ($LASTEXITCODE -eq 0) { return }
    }
    throw 'Docker Engine did not start.'
}

function Initialize-Certificates {
    $tls = Join-Path $state 'tls'
    $ca = Join-Path $tls 'ca.pem'
    $leaf = Join-Path $tls 'server.pem'
    if (!(Test-Path -LiteralPath $leaf)) {
        if (Test-Path -LiteralPath $tls) { throw 'Partial TLS setup found. Inspect .tmp/lan/tls before issuing certificates.' }
        $openssl = (Get-Command openssl.exe -ErrorAction SilentlyContinue).Source
        if (!$openssl) { $openssl = Join-Path $env:ProgramFiles 'Git/usr/bin/openssl.exe' }
        if (!(Test-Path -LiteralPath $openssl)) { throw 'OpenSSL is required to issue the Local LAN certificates.' }
        New-Item -Type Directory -Path $tls | Out-Null
        $sslConfig = Join-Path $tls 'openssl.cnf'
        @"
[req]
distinguished_name=dn
[dn]
[leaf]
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid:always
subjectAltName=IP:127.0.0.1,IP:$VmHostIp
"@ | Set-Content -LiteralPath $sslConfig -Encoding ascii
        $caKey = Join-Path $tls 'ca.key'
        $leafKey = Join-Path $tls 'server.key'
        $leafRequest = Join-Path $tls 'server.csr'
        Invoke-Checked $openssl @('req','-x509','-newkey','rsa:3072','-noenc','-sha256','-days','1825',
            '-config',$sslConfig,'-subj','/CN=OpenGuard Kids LAN CA','-addext','basicConstraints=critical,CA:TRUE,pathlen:0',
            '-addext','keyUsage=critical,keyCertSign,cRLSign','-addext','subjectKeyIdentifier=hash','-keyout',$caKey,'-out',$ca) 2> $null
        Invoke-Checked $openssl @('req','-new','-newkey','rsa:2048','-noenc','-sha256','-config',$sslConfig,
            '-subj','/CN=OpenGuard Kids LAN','-keyout',$leafKey,'-out',$leafRequest) 2> $null
        Invoke-Checked $openssl @('x509','-req','-sha256','-days','365','-in',$leafRequest,'-CA',$ca,'-CAkey',$caKey,
            '-CAcreateserial','-out',$leaf,'-extfile',$sslConfig,'-extensions','leaf')
        Invoke-Checked $openssl @('x509','-in',$ca,'-outform','DER','-out',(Join-Path $tls 'ca.cer'))
    }
    $certificate = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 (Join-Path $tls 'ca.cer')
    if (!(Test-Path -LiteralPath ("Cert:\CurrentUser\Root\" + $certificate.Thumbprint))) {
        Invoke-Checked certutil.exe @('-user','-f','-addstore','Root',(Join-Path $tls 'ca.cer')) | Out-Null
    }
}

function Write-SupabaseProject {
    $inputs = @(git ls-files -- supabase/config.toml supabase/functions supabase/migrations supabase/seed.sql)
    if ($LASTEXITCODE -or !$inputs.Count) { throw 'Could not locate the checked-in Supabase project.' }
    foreach ($inputFile in $inputs) {
        $dest = Join-Path $state $inputFile
        New-Item -Type Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
        Copy-Item -LiteralPath (Join-Path $repo $inputFile) -Destination $dest
    }
    Get-ChildItem -LiteralPath (Join-Path $repo 'supabase/local-lan/migrations') -File -Filter '*.sql' |
        Copy-Item -Destination (Join-Path $state 'supabase/migrations')
    $configFile = Join-Path $state 'supabase/config.toml'
    $config = Get-Content -LiteralPath $configFile -Raw
    $config.Replace('project_id = "openguard-ui-v2"', "project_id = ""$project""").Replace('5432','4632').
        Replace('http://127.0.0.1:5180',$parentUrl).Replace('http://localhost:5180',$parentUrl).
        Replace('inspector_port = 8083','inspector_port = 18083') | Set-Content -LiteralPath $configFile -Encoding utf8NoBOM
    if (!(Select-String -LiteralPath $configFile -SimpleMatch "project_id = ""$project""" -Quiet)) {
        throw 'Local LAN project_id was not set.'
    }
    $dbMetadata = Join-Path $state 'supabase/.temp'
    New-Item -Type Directory -Force -Path $dbMetadata | Out-Null
    $pgImage = 'public.ecr.aws/supabase/postgres:17.11.0.019'
    if (docker image ls $pgImage -q) {
        '17.11.0.019' | Set-Content -LiteralPath (Join-Path $dbMetadata 'postgres-version') -Encoding ascii
    }
    Invoke-Checked node.exe @((Join-Path $PSScriptRoot 'local-lan-secrets.mjs'), $state, $parentUrl)
}

function Show-Status {
    if (Get-Gateway) { Write-Output "Parent Web $parentUrl/login"; Write-Output "Windows Agent https://$($VmHostIp):8443" }
    else { Write-Output 'HTTPS gateway stopped.' }
    docker ps --filter "label=com.supabase.cli.project=$project" --format '{{.Names}} | {{.Status}} | {{.Ports}}'
    if ($LASTEXITCODE -ne 0) { throw 'Docker Engine is unavailable.' }
    Write-Output 'Studio http://127.0.0.1:46323'
}

function Test-PortIsolation {
    # INetFwPolicy2 can read these properties in the normal desktop account.
    $policy = New-Object -ComObject HNetCfg.FwPolicy2
    try { $rule = $policy.Rules.Item('OpenGuard Kids Local - isolate Supabase ports') }
    catch { return $false }
    return $rule.Enabled -and $rule.Direction -eq 1 -and $rule.Action -eq 0 -and $rule.Protocol -eq 6 -and
        $rule.LocalPorts -eq '46320-46329,18083' -and $rule.RemoteAddresses -eq '*' -and $rule.LocalAddresses -eq '*' -and
        $rule.InterfaceTypes -eq 'All' -and ($rule.Profiles -band 7) -eq 7 -and
        $policy.FirewallEnabled(1) -and $policy.FirewallEnabled(2) -and $policy.FirewallEnabled(4)
}

if ($Action -eq 'Status') { Show-Status; return }
if (!(Test-Path -LiteralPath $cli)) { throw 'The repository Supabase CLI is missing. Run npm install in the repository.' }
if ($Action -eq 'Stop') {
    if ($gateway = Get-Gateway) { Stop-Process -Id $gateway.ProcessId -ErrorAction Stop }
    Invoke-Checked node.exe @($binder,'stop')
    return
}

if (!(Get-NetIPAddress -IPAddress $VmHostIp -AddressFamily IPv4 -ErrorAction SilentlyContinue)) {
    throw "The VMware host IP $VmHostIp is unavailable."
}
$guestAddress = $null
if (![ipaddress]::TryParse($VmGuestIp, [ref]$guestAddress) -or $guestAddress.AddressFamily -ne 'InterNetwork') {
    throw 'The VMware guest IPv4 address is invalid.'
}
if (!(Test-Path -LiteralPath $state)) { New-Item -Type Directory -Path $state -Force | Out-Null }
Protect-LocalDirectory
$bindingFile = Join-Path $state 'gateway.json'
if (Test-Path -LiteralPath $bindingFile) {
    $binding = Get-Content -LiteralPath $bindingFile -Raw | ConvertFrom-Json
    if ($binding.hostIp -ne $VmHostIp -or $binding.guestIp -ne $VmGuestIp) { throw 'VMnet8 addresses differ from the saved Local LAN profile.' }
}
@{ hostIp = $VmHostIp; guestIp = $VmGuestIp; port = 8443; upstream = $apiUrl } |
    ConvertTo-Json | Set-Content -LiteralPath $bindingFile -Encoding utf8NoBOM
Start-DockerEngine
if (!(docker network ls --filter "name=^$network$" -q)) {
    if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop and wait for Docker Engine.' }
    Invoke-Checked docker.exe @('network','create','--driver','bridge','--opt','com.docker.network.bridge.host_binding_ipv4=127.0.0.1',$network) | Out-Null
}
$options = (Invoke-Checked docker.exe @('network','inspect','--format','{{json .Options}}',$network) | ConvertFrom-Json)
if ($options.'com.docker.network.bridge.host_binding_ipv4' -ne '127.0.0.1') { throw 'The Docker network must publish local services to loopback.' }
# Docker Desktop may publish CLI ports on all interfaces even with the bridge option.
if (!(Test-PortIsolation)) { throw 'Run scripts/local-lan-firewall.ps1 once from Administrator PowerShell before starting Supabase.' }
Write-SupabaseProject
$startLog = Join-Path $state 'supabase-start.log'
Write-Output 'Starting OpenGuard Kids Supabase Local.'
& node.exe $binder start
if ($LASTEXITCODE -eq 3) {
    & $cli start --workdir $state --network-id $network --log-level warn *> $startLog
    if ($LASTEXITCODE -ne 0) { throw "Supabase bootstrap failed. See $startLog." }
    Invoke-Checked node.exe @($binder,'start')
} elseif ($LASTEXITCODE -ne 0) {
    throw 'Could not start the Local LAN containers.'
}
$healthy = $false
for ($attempt = 0; $attempt -lt 45 -and !$healthy; $attempt++) {
    try {
        $response = Invoke-WebRequest "$apiUrl/functions/v1/ogk-api/auth/session" -SkipHttpErrorCheck -TimeoutSec 3
        $healthy = $response.StatusCode -eq 401 -and ($response.Content | ConvertFrom-Json).error.code -eq 'authentication_required'
    } catch { $healthy = $false }
    if (!$healthy) { Start-Sleep -Seconds 1 }
}
if (!$healthy) { throw 'Supabase Edge Function did not become ready.' }
Invoke-Checked $cli @('migration','up','--local','--workdir',$state,'--network-id',$network)
& $cli status --workdir $state --network-id $network -o json 2> (Join-Path $state 'supabase-status.log') |
    Set-Content -LiteralPath (Join-Path $state 'supabase-status.json') -Encoding utf8NoBOM
if ($LASTEXITCODE -ne 0) { throw 'Supabase status did not return local connection parameters.' }
Initialize-Certificates
if (!(Get-Gateway)) {
    Invoke-Checked npm.cmd @('run','build')
    $gatewayScript = Join-Path $PSScriptRoot 'local-lan-gateway.mjs'
    $dist = Join-Path $repo 'dist'
    $arguments = @("""$gatewayScript""", """$state""", """$dist""")
    $launchOptions = @{
        ArgumentList = $arguments; WindowStyle = 'Hidden'; PassThru = $true
        RedirectStandardOutput = (Join-Path $state 'gateway.log')
        RedirectStandardError = (Join-Path $state 'gateway-error.log')
    }
    $gateway = Start-Process -FilePath (Get-Command node.exe).Source @launchOptions
    for ($attempt = 0; $attempt -lt 50 -and !(Get-Gateway) -and !$gateway.HasExited; $attempt++) { Start-Sleep -Milliseconds 200 }
    if (!(Get-Gateway)) { throw 'HTTPS gateway failed to start. See .tmp/lan/gateway-error.log.' }
}
Show-Status
