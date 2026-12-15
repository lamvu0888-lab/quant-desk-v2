# Per-user installation only. Rerun to replace the single allowed extension ID.
[CmdletBinding()]
param([string]$ExtensionId)
$ErrorActionPreference = 'Stop'
if (!$ExtensionId) { $ExtensionId = Read-Host 'Extension ID from chrome://extensions or edge://extensions' }
if ($ExtensionId -cnotmatch '\A[a-p]{32}\z') { throw 'Expected 32 lowercase letters a through p.' }
$Name = 'com.quantdesk.morning'
$HomeDir = Join-Path $PSScriptRoot '.venv\morning'
$Python = Join-Path $HomeDir 'Scripts\python.exe'
$Manifest = Join-Path $HomeDir "$Name.json"
$Launcher = Join-Path $HomeDir 'launch.cmd'
$Requirements = Join-Path $PSScriptRoot 'morning_requirements.txt'
$Bridge = Join-Path $PSScriptRoot 'morning_native.py'
if (!(Test-Path -LiteralPath $Requirements) -or !(Test-Path -LiteralPath $Bridge)) { throw 'Incomplete morning chart installation.' }

# The installer never puts the connection string in a command line or forwards it to pip.
$Previous = $env:MONITOR_JOURNAL_DSN
$ChartPrevious = $env:QD_MORNING_CHART_DSN
try {
    Remove-Item Env:MONITOR_JOURNAL_DSN -ErrorAction SilentlyContinue
    Remove-Item Env:QD_MORNING_CHART_DSN -ErrorAction SilentlyContinue
    if (!(Test-Path -LiteralPath $Python)) {
        if (Get-Command py.exe -ErrorAction SilentlyContinue) { & py.exe -3 -m venv $HomeDir }
        else { & python.exe -m venv $HomeDir }
        if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.11 or newer and try again.' }
    }
    & $Python -I -m pip install --disable-pip-version-check -r $Requirements
    if ($LASTEXITCODE -ne 0) { throw 'Could not install morning chart requirements.' }
} finally {
    $env:MONITOR_JOURNAL_DSN = $Previous
    $env:QD_MORNING_CHART_DSN = $ChartPrevious
}
$Private = Join-Path $env:LOCALAPPDATA 'QuantDesk\Morning'
[void][IO.Directory]::CreateDirectory($Private)
if ((Get-Item -LiteralPath $Private -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'Choose a local, private profile directory.'
}
$Sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
$Acl = [Security.AccessControl.DirectorySecurity]::new()
$Acl.SetAccessRuleProtection($true, $false)
$Acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($Sid, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
Set-Acl -LiteralPath $Private -AclObject $Acl
Write-Host 'Setup checks a dedicated chart login. The main journal login is never used automatically.'
Write-Host 'If creating a login, enter the owner URL only in the hidden prompt. Only the restricted login is saved.'
& $Python -E -s -B $Bridge --configure
if ($LASTEXITCODE -ne 0) { throw 'Local configuration incomplete. No host registered.' }

# Resolve paths relative to this launcher so spaces and Unicode filenames work.
$Lines = @('@echo off', 'setlocal DisableDelayedExpansion', '"%~dp0Scripts\python.exe" -E -s -B "%~dp0..\..\morning_native.py" "%~1"')
[IO.File]::WriteAllLines($Launcher, [string[]]$Lines, [Text.Encoding]::ASCII)
$Registration = [ordered]@{
    name = $Name
    description = 'Quant Desk premarket chart capture'
    path = $Launcher
    type = 'stdio'
    allowed_origins = @("chrome-extension://$ExtensionId/")
}
[IO.File]::WriteAllText($Manifest, ($Registration | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
foreach ($Browser in @('Google\Chrome', 'Microsoft\Edge')) {
    $Key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey("Software\$Browser\NativeMessagingHosts\$Name")
    try { $Key.SetValue('', $Manifest, [Microsoft.Win32.RegistryValueKind]::String) }
    finally { $Key.Dispose() }
}
Write-Host 'Registered the selected extension for your Windows user in Chrome and Edge.'
