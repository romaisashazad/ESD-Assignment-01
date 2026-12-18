# Part D failure test: stop replica B during the load, then start it again.
# Start the load in ANOTHER window first (90 s), then run this straight after.
#   .\scripts\fail-b.ps1 -StopAfter 20 -DownFor 30
# It prints the exact UTC time B was stopped and started, to compare with the dashboard.
param([int]$StopAfter = 20, [int]$DownFor = 30)
Start-Sleep -Seconds $StopAfter
docker stop qr-app-2 | Out-Null
Write-Host ("B STOPPED at  " + (Get-Date).ToUniversalTime().ToString("HH:mm:ss") + " UTC")
Start-Sleep -Seconds $DownFor
docker start qr-app-2 | Out-Null
Write-Host ("B STARTED at  " + (Get-Date).ToUniversalTime().ToString("HH:mm:ss") + " UTC")
