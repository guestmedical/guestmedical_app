#Requires -RunAsAdministrator
<#
.SYNOPSIS
  Crea o actualiza la tarea programada GuestMedical-Startup.
.DESCRIPTION
  Arranca start_app.bat al inicio de Windows, con retraso ~45s, reinicio ante fallo.
  Ejecutar en PowerShell elevado.
#>
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\config.ps1"

$taskName = $DeployConfig.ScheduledTaskName
$startBat = Join-Path $PSScriptRoot "start_app.bat"
if (-not (Test-Path $startBat)) {
    throw "No se encontro start_app.bat en $startBat"
}

$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$startBat`"" -WorkingDirectory $DeployConfig.ProjectPath

$trigger = New-ScheduledTaskTrigger -AtStartup
# Retraso para que MariaDB_app termine de iniciar
$trigger.Delay = "PT45S"

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Hours 0)

# SYSTEM para que arranque sin sesion de usuario interactiva
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest

$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Host "[INFO] Tarea existente eliminada para recrearla: $taskName"
}

Register-ScheduledTask `
    -TaskName $taskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description "Arranque automatico GuestMedical (Waitress 127.0.0.1:5001) tras inicio de Windows." | Out-Null

$log = Join-Path $PSScriptRoot "runtime\scheduled_task_install.log"
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
"$(Get-Date -Format o) OK task=$taskName" | Set-Content $log -Encoding UTF8

Write-Host "[OK] Tarea programada creada/actualizada: $taskName"
Get-ScheduledTask -TaskName $taskName | Format-List TaskName, State, Description
Get-ScheduledTaskInfo -TaskName $taskName | Format-List LastRunTime, NextRunTime, LastTaskResult
