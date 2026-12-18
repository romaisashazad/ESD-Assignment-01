# Part D: runs ALL the experiments one after another and saves every result.
# Run from the project folder, in PowerShell. Takes about 15 minutes. Do not touch anything while it runs.
#   powershell -ExecutionPolicy Bypass -File .\scripts\part-d.ps1
#
# What it does (HTTP and gRPC each time, 20 rps, fixed rate, client retries OFF):
#   E1  weighted round robin 2:1:1
#   E2  round robin with a 300 ms delay on B, then least request with the same delay
#   E3  round robin + active health checks, stop B during the load, start it again
# Results are saved in docs\results\ (one JSON file per run, shares.txt, summary.csv, timeline.txt).
# At the end it puts everything back to normal (round robin, no delay, B running).

param([switch]$OnlyFailure)   # -OnlyFailure repeats just the B stop/start test (about 4 minutes)
Set-Location (Split-Path $PSScriptRoot)
$root = (Get-Location).Path
$out = Join-Path $root "docs\results"
New-Item -ItemType Directory -Force $out | Out-Null
$rows = @()
$today = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd")

function Stamp { (Get-Date).ToUniversalTime().ToString("HH:mm:ss") }

function Save-Run($label, $iface, $text, $extra) {
    Set-Content -Path (Join-Path $out "$label.json") -Value $text
    try { $r = $text | ConvertFrom-Json } catch { Write-Host "Could not read the result of $label" -ForegroundColor Red; return }
    $script:rows += [pscustomobject]@{
        label = $label; interface = $iface; target_rps = $r.target_rate_rps; actual_rps = $r.actual_send_rate_rps
        sent = $r.requests_sent; ok = $r.successes; failed = $r.failures
        client_p50_ms = $r.client_p50_ms; client_p95_ms = $r.client_p95_ms
        start_utc = $r.started_at_utc; end_utc = $r.ended_at_utc; note = $extra
    }
    Add-Content -Path (Join-Path $out "timeline.txt") -Value "$label  $($r.started_at_utc) -> $($r.ended_at_utc) UTC"
    Write-Host ("   done: sent {0}, ok {1}, failed {2}, client p95 {3} ms" -f $r.requests_sent, $r.successes, $r.failures, $r.client_p95_ms)
}

function Run-Load($label, $iface, $duration, $extra) {
    Write-Host ("[{0}] {1}  ({2}, {3} s)" -f (Stamp), $label, $iface, $duration)
    $text = & (Join-Path $root "scripts\loadgen.ps1") -Interface $iface -Rate 20 -Duration $duration | Out-String
    Save-Run $label $iface $text $extra
    Start-Sleep -Seconds 30   # gap, so the runs are easy to tell apart on the dashboard
}

function Set-Mode($mode) {
    Write-Host ("[{0}] Envoy mode: {1}" -f (Stamp), $mode) -ForegroundColor Cyan
    & (Join-Path $root "scripts\envoy-mode.ps1") -Mode $mode | Out-Null
    Start-Sleep -Seconds 5
}

function Set-Delay($ms) {
    & (Join-Path $root "scripts\delay.ps1") -Replica B -Ms $ms | Out-Null
    Write-Host ("[{0}] delay on B = {1} ms" -f (Stamp), $ms) -ForegroundColor Cyan
}

if (-not $OnlyFailure) { Remove-Item (Join-Path $out "timeline.txt") -ErrorAction SilentlyContinue }
docker start qr-app-1 qr-app-2 qr-app-3 | Out-Null
Set-Delay 0

if (-not $OnlyFailure) {
# ---------- E1: weighted 2:1:1 ----------
Set-Mode "weighted"
Run-Load "e1-weighted-http" "http" 60 "weighted 2:1:1"
Run-Load "e1-weighted-grpc" "grpc" 60 "weighted 2:1:1"

# ---------- E2: round robin vs least request, B slow ----------
Set-Mode "rr"
Set-Delay 300
Run-Load "e2-rr-delay-http" "http" 60 "round robin, B +300 ms"
Run-Load "e2-rr-delay-grpc" "grpc" 60 "round robin, B +300 ms"
Set-Mode "least-request"
Run-Load "e2-lr-delay-http" "http" 60 "least request, B +300 ms"
Run-Load "e2-lr-delay-grpc" "grpc" 60 "least request, B +300 ms"
Set-Delay 0

}

# ---------- E3: failure and recovery with health checks ----------
Set-Mode "health"
Start-Sleep -Seconds 10
foreach ($iface in @("http", "grpc")) {
    $label = "e3-failure-$iface"
    Write-Host ("[{0}] {1}  ({2}, 90 s) - B will be stopped and restarted" -f (Stamp), $label, $iface)
    $job = Start-Job -ScriptBlock {
        param($dir, $i)
        Set-Location $dir
        & (Join-Path $dir "scripts\loadgen.ps1") -Interface $i -Rate 20 -Duration 90 | Out-String
    } -ArgumentList $root, $iface
    Start-Sleep -Seconds 5   # let the load start first
    $failText = & (Join-Path $root "scripts\fail-b.ps1") -StopAfter 20 -DownFor 30 | Out-String
    Write-Host $failText
    $text = Receive-Job -Job $job -Wait
    Remove-Job $job
    Set-Content -Path (Join-Path $out "$label-stop-start.txt") -Value $failText
    Save-Run $label $iface ($text | Out-String) ("B stopped/started: " + ($failText -replace "\s+", " ").Trim())
    Start-Sleep -Seconds 40   # B finishes starting and is healthy again
}

# ---------- put everything back to normal ----------
Set-Mode "rr"
Set-Delay 0

# ---------- check the distribution against the Envoy access logs in Elasticsearch ----------
Write-Host "Waiting 25 s for Filebeat to ship the last Envoy log lines..."
Start-Sleep -Seconds 25
$suffix = if ($OnlyFailure) { "-e3" } else { "" }
$sharesFile = Join-Path $out "shares$suffix.txt"
Remove-Item $sharesFile -ErrorAction SilentlyContinue
foreach ($r in $rows) {
    $s = ([datetime]"$today $($r.start_utc)").AddSeconds(-2).ToString("yyyy-MM-ddTHH:mm:ssZ")
    $e = ([datetime]"$today $($r.end_utc)").AddSeconds(3).ToString("yyyy-MM-ddTHH:mm:ssZ")
    $line = "$($r.label): no data"
    foreach ($field in @("replica.keyword", "replica")) {
        $body = @{
            size = 0
            query = @{ bool = @{ filter = @(
                @{ match_phrase = @{ "service.name" = "envoy" } },
                @{ match_phrase = @{ "envoy.interface" = $r.interface } },
                @{ range = @{ "@timestamp" = @{ gte = $s; lte = $e } } }) } }
            aggs = @{ r = @{ terms = @{ field = $field } } }
        } | ConvertTo-Json -Depth 10
        try {
            $res = Invoke-RestMethod -Method Post -Uri "http://localhost:9200/qr-service-logs-*/_search" -ContentType "application/json" -Body $body
            $b = $res.aggregations.r.buckets
            if ($b.Count -gt 0) {
                $tot = ($b | Measure-Object doc_count -Sum).Sum
                $parts = $b | Sort-Object key | ForEach-Object { "{0}={1} ({2:P0})" -f $_.key, $_.doc_count, ($_.doc_count / $tot) }
                $line = "$($r.label): " + ($parts -join "  ") + "  [Envoy access-log lines: $tot]"
                break
            }
        } catch { $line = "$($r.label): Elasticsearch query failed: $($_.Exception.Message)" }
    }
    Add-Content -Path $sharesFile -Value $line
}

$rows | Export-Csv -Path (Join-Path $out "summary$suffix.csv") -NoTypeInformation
Write-Host ""
Write-Host "================ RESULTS ================" -ForegroundColor Green
$rows | Format-Table label, sent, ok, failed, client_p95_ms, start_utc, end_utc -AutoSize
Get-Content $sharesFile
Write-Host ""
Write-Host "Saved in docs\results\ . Now send me:  the table above, the lines above, and docs\results\*-stop-start.txt" -ForegroundColor Green
