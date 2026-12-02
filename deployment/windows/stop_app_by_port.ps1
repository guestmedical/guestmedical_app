# Fallback: detiene el proceso que escucha 127.0.0.1:5001 SOLO si el CommandLine
# contiene waitress-serve o wsgi_local (no mata otros Python).
$ErrorActionPreference = "Stop"
$port = 5001
$conn = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
    Select-Object -First 1
if (-not $conn) {
    Write-Host "[INFO] Nadie escucha en 127.0.0.1:$port"
    exit 0
}
$proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($conn.OwningProcess)"
$cmd = $proc.CommandLine
if ($cmd -notmatch "waitress-serve|wsgi_local") {
    Write-Host "[ERROR] PID $($proc.ProcessId) en puerto $port no parece GuestMedical Waitress. No se detuvo."
    Write-Host "CommandLine: $cmd"
    exit 1
}
Stop-Process -Id $proc.ProcessId -Force
$pidFile = Join-Path $PSScriptRoot "runtime\app.pid"
if (Test-Path $pidFile) { Remove-Item $pidFile -Force }
Write-Host "[OK] Detenido PID $($proc.ProcessId)"
exit 0
