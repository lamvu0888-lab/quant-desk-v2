param([ValidateSet('Install','Start','Stop','Restart','Disable','Status')][string]$Action='Status')
$ErrorActionPreference='Stop'
$name='Quant Desk Schwab Recorder'
$python=Join-Path $PSScriptRoot '.recorder-venv\Scripts\python.exe'
function Stop-RecorderSafely {
   $dir=Join-Path $PSScriptRoot 'monitor_data/runtime'
   $pidfile=Join-Path $dir 'recorder.pid'
   if(Test-Path $pidfile){
     $ownerPid=(Get-Content $pidfile -Raw).Trim()
     [IO.File]::WriteAllText((Join-Path $dir 'recorder.stop'),$ownerPid)
     for($i=0;$i -lt 45 -and (Test-Path $pidfile);$i++){Start-Sleep -Seconds 1}
     if(Test-Path $pidfile){throw 'Recorder did not acknowledge stop. Check the health page and running processes.'}
   }
}
switch($Action){
 'Install' {
   if(!(Test-Path $python)){throw 'Run SETUP_THIS_PC.cmd or START_SCHWAB_HEATMAP.cmd in this folder first.'}
   $identity=[Security.Principal.WindowsIdentity]::GetCurrent().Name
   $credential=Get-Credential -UserName $identity -Message 'Windows account for unattended startup (use the Windows account password)'
   if(!$credential){throw 'Installation canceled'}
   $run=New-ScheduledTaskAction -Execute $python -Argument ('"'+(Join-Path $PSScriptRoot 'schwab_depth_bridge.py')+'"') -WorkingDirectory $PSScriptRoot
   $schedule=New-ScheduledTaskTrigger -AtStartup
   $settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
   Register-ScheduledTask -TaskName $name -Action $run -Trigger $schedule -Settings $settings -User $credential.UserName -Password $credential.GetNetworkCredential().Password -Force | Out-Null
   Start-ScheduledTask -TaskName $name
 }
 'Start' {Start-ScheduledTask -TaskName $name}
 'Stop' {Stop-RecorderSafely}
 'Restart' {Stop-RecorderSafely; Start-ScheduledTask -TaskName $name}
 'Disable' {Disable-ScheduledTask -TaskName $name | Out-Null}
}
Get-ScheduledTask -TaskName $name | Select-Object TaskName,State
