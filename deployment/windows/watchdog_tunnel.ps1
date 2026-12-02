#Requires -Version 5.1
<#
.SYNOPSIS
  Watchdog del Microsoft Dev Tunnel de GuestMedical.
  Si el proceso murio, el log dice Unauthorized, o la URL publica no responde,
  reinicia `devtunnel host guestmedical-windows`.

.NOTES
  Pensado para tarea programada cada pocos minutos (sesion de usuario).
  Uso manual:  powershell -File watchdog_tunnel.ps1
               powershell -File watchdog_tunnel.ps1 -ForceRestart
#>
param(
    [switch]$ForceRestart,
    [int]$HttpTimeoutSec = 20,
    [int]$CooldownoldownMinutes = 3
)

$ErrorActionPreference = "Continue"
. "$PSScriptRoot\config.ps1"

$Project   = $DeployConfig.ProjectPath
$Runtime   = Join-Path $PSScriptRoot "runtime"
$LogDir    = Join-Path $Project "logs"
$PidFile   = Join-Path $Runtime "devtunnel.pid"
$StdoutLog = Join-Path $LogDir "devtunnel_stdout.log"
$StderrLog = Join-Path $LogDir "devtunnel_stderr.log"
$WatchLog  = Join-Path $LogDir "tunnel_watchdog.log"
$StateFile = Join-Path $Runtime "tunnel_watchdog_state.json"
$DevTunnel = $DeployConfig.DevTunnelExe
$TunnelName = $DeployConfig.TunnelName
$PublicUrl  = $DeployConfig.TunnelPublicHint.TrimEnd("/") + "/acceso"
$LocalUrl   = "http://127.0.0.1:$($DeployConfig.AppPort)/acceso"

function Write-WatchLog {
    param([string]$Message, [string]$Level = "INFO")
    if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Force -Path $LogDir | Out-Null }
    if (-not (Test-Path $Runtime)) { New-Item -ItemType Directory -Force -Path $Runtime | Out-Null }
    $line = "{0:yyyy-MM-dd HH:mm:ss} [{1}] {2}" -f (Get-Date), $Level, $Message
    Add-Content -Path $WatchLog -Value $line -Encoding UTF8
    Write-Host $line
}

function Test-HttpOk {
    param([string]$Url, [int]$TimeoutSec)
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec -MaximumRedirection 5
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500)
    } catch {
        return $false
    }
}

function Get-TunnelHostPids {
    $procs = @()
    try {
        $procs = @(Get-CimInstance Win32_Process -Filter "Name='devtunnel.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -match "host\s+$([regex]::Escape($TunnelName))" })
    } catch {}
    return @($procs | ForEach-Object { $_.ProcessId })
}

function Get-RegisteredTunnelPid {
    if (-not (Test-Path $PidFile)) { return $null }
    $raw = (Get-Content $PidFile -Raw -ErrorAction SilentlyContinue)
    if (-not $raw) { return $null }
    $pidVal = $raw.Trim()
    if ($pidVal -match '^\d+$') { return [int]$pidVal }
    return $null
}

function Test-ProcessAlive {
    param([int]$ProcessId)
    if ($ProcessId -le 0) { return $false }
    try {
        $p = Get-Process -Id $ProcessId -ErrorAction Stop
        return ($null -ne $p)
    } catch {
        return $false
    }
}

function Test-UnauthorizedInLogs {
    $patterns = @(
        "Not authorized",
        "Unauthorized",
        "access token is not valid",
        "Refreshed tunnel access token is not valid"
    )
    foreach ($logPath in @($StderrLog, $StdoutLog)) {
        if (-not (Test-Path $logPath)) { continue }
        try {
            $tail = Get-Content $logPath -Tail 40 -ErrorAction SilentlyContinue
            if (-not $tail) { continue }
            $text = ($tail -join "`n")
            foreach ($pat in $patterns) {
                if ($text -match [regex]::Escape($pat)) { return $true }
            }
        } catch {}
    }
    return $false
}

function Get-LastRestartUtc {
    if (-not (Test-Path $StateFile)) { return $null }
    try {
        $j = Get-Content $StateFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($j.lastRestartUtc) { return [datetime]::Parse($j.lastRestartUtc).ToUniversalTime() }
    } catch {}
    return $null
}

function Set-LastRestartUtc {
    $obj = @{ lastRestartUtc = (Get-Date).ToUniversalTime().ToString("o") }
    $obj | ConvertTo-Json | Set-Content -Path $StateFile -Encoding UTF8
}

function Stop-TunnelHost {
    $pids = @()
    $reg = Get-RegisteredTunnelPid
    if ($reg) { $pids += $reg }
    $pids += Get-TunnelHostPids
    $pids = $pids | Select-Object -Unique
    foreach ($id in $pids) {
        if (Test-ProcessAlive -ProcessId $id) {
            Write-WatchLog "Deteniendo Dev Tunnel PID=$id"
            Stop-Process -Id $id -Force -ErrorAction SilentlyContinue
        }
    }
    Start-Sleep -Seconds 2
    if (Test-Path $PidFile) { Remove-Item $PidFile -Force -ErrorAction SilentlyContinue }
}

function Start-TunnelHost {
    if (-not (Test-Path $DevTunnel)) {
        Write-WatchLog "No se encuentra devtunnel.exe: $DevTunnel" "ERROR"
        return $false
    }

    # Truncar stderr para no re-detectar Unauthorized viejo tras el reinicio
    try {
        if (Test-Path $StderrLog) {
            $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
            $bak = Join-Path $LogDir ("devtunnel_stderr.{0}.bak" -f $stamp)
            Move-Item -Path $StderrLog -Destination $bak -Force -ErrorAction SilentlyContinue
        }
    } catch {}

    Add-Content -Path $StdoutLog -Value ("`n[{0}] watchdog: reiniciando host {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $TunnelName) -Encoding UTF8

    $p = Start-Process -FilePath $DevTunnel `
        -ArgumentList @("host", $TunnelName) `
        -WorkingDirectory $Project `
        -WindowStyle Hidden `
        -RedirectStandardOutput $StdoutLog `
        -RedirectStandardError $StderrLog `
        -PassThru

    if (-not $p) {
        Write-WatchLog "Start-Process fallo al lanzar Dev Tunnel" "ERROR"
        return $false
    }

    Set-Content -Path $PidFile -Value $p.Id -Encoding ASCII
    Set-LastRestartUtc
    Write-WatchLog "Dev Tunnel reiniciado PID=$($p.Id)"

    Start-Sleep -Seconds 8
    if (-not (Test-ProcessAlive -ProcessId $p.Id)) {
        Write-WatchLog "El proceso del tunel murio justo despues de arrancar" "ERROR"
        return $false
    }
    return $true
}

# --- evaluacion ---
Write-WatchLog "Chequeo iniciado ForceRestart=$ForceRestart"

$reasons = New-Object System.Collections.Generic.List[string]

$regPid = Get-RegisteredTunnelPid
$hostPids = Get-TunnelHostPids
$processOk = $false
if ($regPid -and (Test-ProcessAlive -ProcessId $regPid)) {
    $processOk = $true
} elseif ($hostPids.Count -gt 0) {
    $processOk = $true
    if (-not $regPid) {
        Set-Content -Path $PidFile -Value $hostPids[0] -Encoding ASCII
        Write-WatchLog "PID file recuperado desde proceso vivo $($hostPids[0])"
    }
}

if (-not $processOk) {
    [void]$reasons.Add("proceso_devtunnel_ausente")
}

if (Test-UnauthorizedInLogs) {
    [void]$reasons.Add("token_unauthorized_en_log")
}

$localOk = Test-HttpOk -Url $LocalUrl -TimeoutSec 8
if (-not $localOk) {
    Write-WatchLog "App local no responde en $LocalUrl (no se reinicia tunel si la app esta caída; revise start_app.bat)" "WARN"
    # Si la app local esta caída, reiniciar el tunel no ayuda. Solo forzamos si -ForceRestart.
    if (-not $ForceRestart) {
        Write-WatchLog "Chequeo terminado sin accion (app local down)"
        exit 0
    }
}

$publicOk = $false
if ($processOk -and -not ($reasons -contains "token_unauthorized_en_log")) {
    $publicOk = Test-HttpOk -Url $PublicUrl -TimeoutSec $HttpTimeoutSec
    if (-not $publicOk) {
        [void]$reasons.Add("url_publica_sin_respuesta")
    }
} elseif ($processOk -and ($reasons -contains "token_unauthorized_en_log")) {
    # No hace falta probar URL: ya sabemos que el token fallo
} else {
    [void]$reasons.Add("url_publica_sin_host")
}

if ($ForceRestart) {
    [void]$reasons.Add("force_restart")
}

if ($reasons.Count -eq 0 -and $publicOk) {
    Write-WatchLog "Tunel sano. URL OK: $PublicUrl"
    exit 0
}

# Cooldown anti-bucle
$last = Get-LastRestartUtc
if ($last -and -not $ForceRestart) {
    $elapsed = (Get-Date).ToUniversalTime() - $last
    if ($elapsed.TotalMinutes -lt $CooldownMinutes) {
        Write-WatchLog ("Reinicio omitido por cooldown ({0:N1} min < {1} min). Motivos: {2}" -f $elapsed.TotalMinutes, $CooldownMinutes, ($reasons -join ", ")) "WARN"
        exit 0
    }
}

Write-WatchLog ("Tunel enfermo. Motivos: {0}" -f ($reasons -join ", ")) "WARN"
Stop-TunnelHost
$ok = Start-TunnelHost
if (-not $ok) {
    Write-WatchLog "Fallo al reiniciar Dev Tunnel" "ERROR"
    exit 1
}

# Verificar URL tras reinicio (best-effort)
Start-Sleep -Seconds 5
if (Test-HttpOk -Url $PublicUrl -TimeoutSec $HttpTimeoutSec) {
    Write-WatchLog "Recuperacion OK. URL publica responde: $PublicUrl"
    exit 0
}

Write-WatchLog "Tunel reiniciado pero la URL aun no responde (puede tardar unos segundos). Revise logs." "WARN"
exit 0
