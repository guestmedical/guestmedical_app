#Requires -RunAsAdministrator
<#
.SYNOPSIS
  Instala el servicio Windows de Cloudflare Tunnel usando un token.
.NOTES
  - NO escriba el token en este archivo ni en config.ps1.
  - El token se pide por Prompt seguro o como parametro en memoria de sesion.
  - Ejecutar SOLO despues de confirmar quien administra el DNS y crear el Public Hostname.
#>
param(
    [Parameter(Mandatory = $false)]
    [string]$Token
)

$ErrorActionPreference = "Stop"
$cloudflared = "C:\Cloudflared\cloudflared.exe"

if (-not (Test-Path $cloudflared)) {
    throw "Falta cloudflared. Ejecute primero install_cloudflared.ps1"
}

if ([string]::IsNullOrWhiteSpace($Token)) {
    $secure = Read-Host "Pegue el token de Cloudflare Tunnel (no se guardara en disco)" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $Token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

if ([string]::IsNullOrWhiteSpace($Token)) {
    throw "Token vacio. Abortando."
}

$existing = Get-Service -Name "cloudflared" -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "[INFO] Servicio cloudflared ya existe. Estado: $($existing.Status)"
    Write-Host "[INFO] Si necesita reinstalar, desinstale antes: & '$cloudflared' service uninstall"
    exit 0
}

Write-Host "[INFO] Instalando servicio cloudflared (el token no se imprime)..."
& $cloudflared service install $Token
if ($LASTEXITCODE -ne 0) {
    throw "cloudflared service install fallo con codigo $LASTEXITCODE"
}

# Limpiar variable de sesion
$Token = $null
Remove-Variable Token -ErrorAction SilentlyContinue

Set-Service -Name cloudflared -StartupType Automatic
Start-Service cloudflared
Start-Sleep -Seconds 2
Get-Service cloudflared | Format-List Name, Status, StartType
sc.exe query cloudflared

Write-Host "[OK] Servicio instalado. Verifique Public Hostname en Cloudflare Zero Trust."
Write-Host "[INFO] Hostname esperado: app1.guestmedical.com.ec -> http://127.0.0.1:5001"
