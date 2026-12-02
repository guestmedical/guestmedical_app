#Requires -RunAsAdministrator
<#
.SYNOPSIS
  Descarga cloudflared oficial (Windows amd64) a C:\Cloudflared\cloudflared.exe
.NOTES
  NO instala el servicio del tunel ni solicita token.
  El servicio con token se instalara solo cuando se confirme la administracion DNS.
#>
$ErrorActionPreference = "Stop"

$destDir = "C:\Cloudflared"
$destExe = Join-Path $destDir "cloudflared.exe"
$downloadUrl = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"

New-Item -ItemType Directory -Force -Path $destDir | Out-Null

if (Test-Path $destExe) {
    Write-Host "[INFO] Ya existe $destExe"
    & $destExe --version
    exit 0
}

Write-Host "[INFO] Descargando cloudflared desde GitHub releases..."
$tmp = Join-Path $env:TEMP "cloudflared-windows-amd64.exe"
Invoke-WebRequest -Uri $downloadUrl -OutFile $tmp -UseBasicParsing
Copy-Item $tmp $destExe -Force
Remove-Item $tmp -Force -ErrorAction SilentlyContinue

if (-not (Test-Path $destExe)) {
    throw "Fallo al instalar cloudflared en $destExe"
}

& $destExe --version
Write-Host "[OK] cloudflared listo en $destExe"
Write-Host "[INFO] NO se instalo el servicio. Use install_tunnel_service.ps1 solo tras confirmar DNS."
