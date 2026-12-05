# Run once from an Administrator PowerShell on the host.
[CmdletBinding()]
param(
    [string]$VmHostIp = '192.168.56.1',
    [string]$VmGuestIp = '192.168.56.10'
)
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (!([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this command from an elevated host PowerShell.'
}
$vmnet = Get-NetIPAddress -AddressFamily IPv4 -IPAddress $VmHostIp
if ($vmnet.InterfaceAlias -notlike '*VMware*VMnet8*') { throw 'Expected the VMnet8 adapter.' }
if (([ipaddress]$VmGuestIp).AddressFamily -ne 'InterNetwork') { throw 'Expected a guest IPv4 address.' }
$block = 'OpenGuardKids-LAN-BlockSupabasePorts'
$allow = 'OpenGuardKids-LAN-AllowVmwareHttps'
$existing = Get-NetFirewallRule -Name $block -ErrorAction SilentlyContinue
if ($existing) {
    Set-NetFirewallRule -Name $block -InterfaceType Any -ErrorAction Stop
} else {
    $options = @{ Name=$block; DisplayName='OpenGuard Kids Local - isolate Supabase ports'; Direction='Inbound'
        Action='Block'; Enabled='True'; Profile='Any'; Protocol='TCP'; LocalPort=@('46320-46329','18083') }
    New-NetFirewallRule @options -ErrorAction Stop | Out-Null
}
if (!(Get-NetFirewallRule -Name $allow -ErrorAction SilentlyContinue)) {
    $options = @{ Name=$allow; DisplayName='OpenGuard Kids Local - VMnet8 HTTPS'; Direction='Inbound'
        Action='Allow'; Enabled='True'; Profile='Any'; Protocol='TCP'; LocalPort=8443; LocalAddress=$VmHostIp
        RemoteAddress=$VmGuestIp; InterfaceAlias=$vmnet.InterfaceAlias }
    New-NetFirewallRule @options -ErrorAction Stop | Out-Null
}
Get-NetFirewallRule -Name $block,$allow | Select-Object Name,Enabled,Action
