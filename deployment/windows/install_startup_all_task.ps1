#Requires -RunAsAdministrator
<#
.SYNOPSIS
  Crea/actualiza la tarea GuestMedical-Startup-All (app + Dev Tunnel) al iniciar sesion.
.NOTES
  Dev Tunnel necesita la sesion del usuario (login Microsoft). Por eso usa AtLogon,
  no SYSTEM al arrancar Windows sin usuario.
#>
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\config.ps1"

$taskName = "GuestMedical-Startup-All"
$startBat = Join-Path $PSScriptRoot "start_all.bat"
if (-not (Test-Path $startBat)) { throw "Falta start_all.bat" }

$userId = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$startBat`" /nopause" -WorkingDirectory $DeployConfig.ProjectPath
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $userId
$trigger.Delay = "PT45S"

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Hours 0)

$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Highest

$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Host "[INFO] Tarea existente recreada: $taskName"
}

Register-ScheduledTask `
    -TaskName $taskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description "Arranque GuestMedical: Waitress 127.0.0.1:5001 + Microsoft Dev Tunnel guestmedical-windows" | Out-Null

$log = Join-Path $PSScriptRoot "runtime\scheduled_task_all_install.log"
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
"$(Get-Date -Format o) OK task=$taskName user=$userId" | Set-Content $log -Encoding UTF8

Write-Host "[OK] Tarea creada: $taskName (al iniciar sesion de $userId, delay 45s)"
Get-ScheduledTask -TaskName $taskName | Format-List TaskName, State
Write-Host "Prueba manual: $startBat"
