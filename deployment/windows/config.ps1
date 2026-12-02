# GuestMedical — variables de despliegue Windows (editables)
# NO guardar tokens de Cloudflare en este archivo.

$DeployConfig = @{
    AppName            = "GuestMedical"
    Domain             = "guestmedical.com.ec"
    Subdomain          = "app1"
    PublicHostname     = "app1.guestmedical.com.ec"
    PublicUrl          = "https://app1.guestmedical.com.ec"
    AppPort            = 5001
    ListenAddress      = "127.0.0.1"
    ProjectPath        = "C:\Users\WINDOWS 11 PRO\OneDrive\Desktop\APP GUESTMEDICAL\app.guestmedical.com.ec"
    VenvPython         = "C:\Users\WINDOWS 11 PRO\OneDrive\Desktop\APP GUESTMEDICAL\app.guestmedical.com.ec\.venv\Scripts\python.exe"
    WaitressExe        = "C:\Users\WINDOWS 11 PRO\OneDrive\Desktop\APP GUESTMEDICAL\app.guestmedical.com.ec\.venv\Scripts\waitress-serve.exe"
    WsgiModule         = "wsgi_local:application"
    TunnelName         = "guestmedical-windows"
    TunnelPublicHint   = "https://sgmzws1s-5001.use2.devtunnels.ms"
    DevTunnelExe       = "C:\Users\WINDOWS 11 PRO\AppData\Local\Microsoft\WinGet\Packages\Microsoft.devtunnel_Microsoft.Winget.Source_8wekyb3d8bbwe\devtunnel.exe"
    CloudflaredPath    = "C:\Cloudflared\cloudflared.exe"
    ScheduledTaskName  = "GuestMedical-Startup-All"
    MariaDbServiceName = "MariaDB_app"
    MariaDbPort        = 3307
    DbName             = "guestmedical_app"
    DbUser             = "guestmedical_app"
}
