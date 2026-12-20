# Runs the FinSight check once a day and emails what changed.
#   .\schedule.ps1                 daily at 08:00
#   .\schedule.ps1 -Time 18:30     daily at another time
#   .\schedule.ps1 -Remove         stop the daily check
#   .\schedule.ps1 -WhatIf         show what would happen, change nothing
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidatePattern('^([01]\d|2[0-3]):[0-5]\d$')][string]$Time = '08:00',
    [switch]$Remove
)
$ErrorActionPreference = 'Stop'
$name = 'FinSight daily check'

if ($Remove) {
    if ($PSCmdlet.ShouldProcess($name, 'Remove scheduled task')) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "Removed '$name'."
    }
    return
}

# pythonw runs without opening a window; the last run is logged in the data folder.
$python = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $python)) { throw 'Run .\start.ps1 once first, so the app is installed.' }

$action = New-ScheduledTaskAction -Execute "`"$python`"" `
    -Argument '-m finsight.cli --digest --email --mode live' -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
# StartWhenAvailable runs a missed check when the computer is next on.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1)
$task = New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings `
    -Description 'Checks followed companies and emails what changed.'

if ($PSCmdlet.ShouldProcess($name, "Schedule daily at $Time")) {
    Register-ScheduledTask -TaskName $name -InputObject $task -Force | Out-Null
    Write-Host "Scheduled '$name' every day at $Time."
}
