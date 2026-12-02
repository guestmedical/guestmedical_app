<#
.SYNOPSIS
  Instala la tarea GuestMedical-Tunnel-Watchdog (cada 5 minutos).
  Revisa el Dev Tunnel y lo reinicia si cayo o el token es invalido.
#>
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\config.ps1"

$taskName = "GuestMedical-Tunnel-Watchdog"
$script = Join-Path $PSScriptRoot "watchdog_tunnel.ps1"
if (-not (Test-Path $script)) { throw "Falta watchdog_tunnel.ps1" }

$userId = "$env:USERDOMAIN\$env:USERNAME"
$psArgs = "-NoProfile -ExecutionPolicy Bypass -File `"$script`""

function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = New-Object Security.Principal.WindowsPrincipal($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Host "[INFO] Tarea existente eliminada: $taskName"
}

$action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument $psArgs `
    -WorkingDirectory $DeployConfig.ProjectPath

$trigger = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) `
    -RepetitionInterval (New-TimeSpan -Minutes 5) `
    -RepetitionDuration (New-TimeSpan -Days 9999)

$triggerLogon = New-ScheduledTaskTrigger -AtLogOn -User $userId
$triggerLogon.Delay = "PT2M"

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 4)

# Interactive + Limited suele funcionar sin elevacion para el usuario actual
$runLevel = if (Test-IsAdmin) { "Highest" } else { "Limited" }
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel $runLevel

try {
    Register-ScheduledTask `
        -TaskName $taskName `
        -Action $action `
        -Trigger @($trigger, $triggerLogon) `
        -Settings $settings `
        -Principal $principal `
        -Description "Watchdog Dev Tunnel GuestMedical: reinicia si cae o token Unauthorized (cada 5 min)" | Out-Null
} catch {
    Write-Host "[WARN] Register-ScheduledTask fallo: $($_.Exception.Message)"
    Write-Host "[INFO] Intentando schtasks con XML..."

    $xmlPath = Join-Path $PSScriptRoot "runtime\tunnel_watchdog_task.xml"
    New-Item -ItemType Directory -Force -Path (Split-Path $xmlPath) | Out-Null

    # Escapar para XML
    $scriptXml = [System.Security.SecurityElement]::Escape($script)
    $workXml = [System.Security.SecurityElement]::Escape($DeployConfig.ProjectPath)
    $userXml = [System.Security.SecurityElement]::Escape($userId)
    $startBoundary = (Get-Date).AddMinutes(1).ToString("s")

    $xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Watchdog Dev Tunnel GuestMedical</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <Repetition>
        <Interval>PT5M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>$startBoundary</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>$userXml</UserId>
      <Delay>PT2M</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$userXml</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT4M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>powershell.exe</Command>
      <Arguments>-NoProfile -ExecutionPolicy Bypass -File "$scriptXml"</Arguments>
      <WorkingDirectory>$workXml</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
    Set-Content -Path $xmlPath -Value $xml -Encoding Unicode
    $out = & schtasks.exe /Create /TN $taskName /XML $xmlPath /F 2>&1
    Write-Host ($out | Out-String)
    if ($LASTEXITCODE -ne 0) {
        throw "No se pudo registrar la tarea $taskName. Ejecute como Administrador: $($out | Out-String)"
    }
}

$log = Join-Path $PSScriptRoot "runtime\scheduled_task_watchdog_install.log"
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
"$(Get-Date -Format o) OK task=$taskName user=$userId interval=5min admin=$(Test-IsAdmin) runLevel=$runLevel" | Set-Content $log -Encoding UTF8

Write-Host "[OK] Tarea creada: $taskName"
Write-Host "     Intervalo: cada 5 minutos (+ 2 min tras iniciar sesion)"
Write-Host "     Log: $($DeployConfig.ProjectPath)\logs\tunnel_watchdog.log"
Write-Host "Prueba manual:"
Write-Host "  powershell -NoProfile -ExecutionPolicy Bypass -File `"$script`""
Get-ScheduledTask -TaskName $taskName | Format-List TaskName, State
