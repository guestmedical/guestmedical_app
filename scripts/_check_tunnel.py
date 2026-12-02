# -*- coding: utf-8 -*-
import os
import subprocess
import sys
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

ROOT = Path(r"C:\Users\WINDOWS 11 PRO\OneDrive\Desktop\APP GUESTMEDICAL\app.guestmedical.com.ec")
out = []

def add(msg):
    out.append(msg)
    print(msg)

# PIDs
for name in ("app.pid", "devtunnel.pid"):
    p = ROOT / "deployment" / "windows" / "runtime" / name
    if p.exists():
        pid = p.read_text(encoding="utf-8", errors="ignore").strip()
        add(f"{name}={pid}")
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True)
        alive = pid in r.stdout and "No tasks" not in r.stdout and "INFO:" not in r.stdout
        add(f"  alive={alive}")
    else:
        add(f"{name}=MISSING")

# processes
r = subprocess.run(["powershell", "-NoProfile", "-Command",
    "Get-Process cloudflared,devtunnel,python -EA SilentlyContinue | Select-Object Id,ProcessName | Format-Table -AutoSize | Out-String"],
    capture_output=True, text=True)
add("processes:\n" + (r.stdout or r.stderr or "(none)"))

# port 5001
r = subprocess.run(["powershell", "-NoProfile", "-Command",
    "Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 5001 -State Listen -EA SilentlyContinue | Select OwningProcess | Out-String"],
    capture_output=True, text=True)
add("port5001:\n" + (r.stdout.strip() or "(not listening)"))

def probe(url):
    try:
        req = Request(url, headers={"User-Agent": "GuestMedical-check"})
        with urlopen(req, timeout=15) as resp:
            return f"OK status={resp.status}"
    except HTTPError as e:
        return f"HTTP {e.code}"
    except Exception as e:
        return f"FAIL {type(e).__name__}: {e}"

for url in (
    "http://127.0.0.1:5001/acceso",
    "https://sgmzws1s-5001.use2.devtunnels.ms/",
    "https://sgmzws1s-5001.use2.devtunnels.ms/acceso",
    "https://app1.guestmedical.com.ec/",
):
    add(f"{url} -> {probe(url)}")

# last tunnel errors
err = ROOT / "logs" / "devtunnel_stderr.log"
if err.exists():
    lines = err.read_text(encoding="utf-8", errors="replace").strip().splitlines()
    add("tunnel_stderr_tail:")
    for line in lines[-8:]:
        add("  " + line)

(ROOT / "scripts" / "_tunnel_status.txt").write_text("\n".join(out), encoding="utf-8")
