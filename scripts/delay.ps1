# Part D: switch a fixed delay on or off for ONE replica while it runs (no restart).
#   .\scripts\delay.ps1 -Replica B -Ms 300     # every request to B now takes 300 ms longer
#   .\scripts\delay.ps1 -Replica B -Ms 0       # back to normal
param(
    [Parameter(Mandatory = $true)][ValidateSet("A", "B", "C")][string]$Replica,
    [Parameter(Mandatory = $true)][int]$Ms
)
$n = @{ A = 1; B = 2; C = 3 }[$Replica]
docker exec "qr-app-$n" sh -c "echo $Ms > /tmp/a3_delay_ms"
Write-Host "Replica $Replica (qr-app-$n): delay is now $Ms ms"
