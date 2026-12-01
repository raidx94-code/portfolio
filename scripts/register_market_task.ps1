# Register (or remove) the "Market Data" scheduled task.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\register_market_task.ps1 [-Remove]
# The task runs scripts\update_market.cmd from the dedicated clone D:\claude\portfolio-data
# on weekdays at 15:45 / 17:00 (institutional flows) and 21:50 / 22:40 (margin).
# Missed runs start when the PC is back on (StartWhenAvailable); it does not wake the PC.
# ASCII only.
param([switch]$Remove)

$taskPath = '\Portfolio\'
$taskName = 'Market Data'
$clone = 'D:\claude\portfolio-data'

if ($Remove) {
    Unregister-ScheduledTask -TaskPath $taskPath -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "removed $taskPath$taskName"
    exit 0
}

$cmd = Join-Path $clone 'scripts\update_market.cmd'
$vbs = Join-Path $clone 'scripts\run_hidden.vbs'
if (-not (Test-Path $cmd)) { Write-Error "missing $cmd (clone the repo to $clone first)"; exit 1 }

$user = "$env:USERDOMAIN\$env:USERNAME"
$days = 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'
$triggers = foreach ($at in '15:45', '17:00', '21:50', '22:40') {
    New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At $at
}
$action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ("//B //Nologo `"" + $vbs + "`" `"" + $cmd + "`"") -WorkingDirectory $clone
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskPath $taskPath -TaskName $taskName -Action $action -Trigger $triggers `
    -Settings $settings -Principal $principal -Description 'Fetch TWSE/TPEx daily reports and push to GitHub Pages' -Force | Out-Null
Write-Output "registered $taskPath$taskName"
