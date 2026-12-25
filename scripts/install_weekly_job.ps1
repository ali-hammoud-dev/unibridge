# Creates a Windows scheduled task that syncs both campuses every Sunday at 02:00.
# If the computer is off at that time, the task runs when the computer is on again.
$ErrorActionPreference = "Stop"

$taskName = "UniBridge weekly sync"
$script = Join-Path $PSScriptRoot "weekly_sync.bat"

$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"`"$script`"`""
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At "02:00"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "Done. '$taskName' will run every Sunday at 02:00."
Write-Host "Docker Desktop must be running at that time."
