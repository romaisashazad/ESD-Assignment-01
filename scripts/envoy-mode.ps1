# Switch Envoy to another routing setup. Run from the project folder, in PowerShell:
#   powershell -ExecutionPolicy Bypass -File .\scripts\envoy-mode.ps1 -Mode rr
# Modes: a-only (Parts A and B), rr (Part C), weighted (2:1:1), least-request, health
param([Parameter(Mandatory = $true)][ValidateSet("a-only", "rr", "weighted", "least-request", "health")][string]$Mode)
$env:ENVOY_CONFIG = "envoy-$Mode.yaml"
docker compose up -d --no-deps --force-recreate envoy   # always reload the config
Start-Sleep -Seconds 6
Write-Host "Envoy now uses $env:ENVOY_CONFIG. Replica addresses it knows:"
curl.exe -s http://localhost:9901/clusters | Select-String "::[0-9.]+:(5000|50051)::(cx_active|health_flags|weight)"
