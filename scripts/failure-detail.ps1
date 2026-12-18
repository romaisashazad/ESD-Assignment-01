# After part-d.ps1: read the Envoy access logs in Elasticsearch and show, for the B stop/start test,
#   when the last request went to B, when the first and last failure happened, and when B got traffic again.
#   powershell -ExecutionPolicy Bypass -File .\scripts\failure-detail.ps1
Set-Location (Split-Path $PSScriptRoot)
$out = "docs\results"
$today = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd")
$report = @()

function Query($body) {
    Invoke-RestMethod -Method Post -Uri "http://localhost:9200/qr-service-logs-*/_search" `
        -ContentType "application/json" -Body ($body | ConvertTo-Json -Depth 12)
}
function Iso($t, $add) { ([datetime]"$today $t").AddSeconds($add).ToString("yyyy-MM-ddTHH:mm:ss.fffZ") }
function Hms($iso) { if ($iso) { ([datetime]$iso).ToUniversalTime().ToString("HH:mm:ss.fff") } else { "none" } }

foreach ($iface in @("http", "grpc")) {
    $run = Get-Content "$out\e3-failure-$iface.json" | ConvertFrom-Json
    $ss = Get-Content "$out\e3-failure-$iface-stop-start.txt" | Out-String
    $stop = [regex]::Match($ss, "STOPPED at\s+(\d\d:\d\d:\d\d)").Groups[1].Value
    $start = [regex]::Match($ss, "STARTED at\s+(\d\d:\d\d:\d\d)").Groups[1].Value
    $from = Iso $run.started_at_utc -3
    $to = Iso $run.ended_at_utc 5
    $base = @(@{ match_phrase = @{ "service.name" = "envoy" } }, @{ match_phrase = @{ "envoy.interface" = $iface } })

    if ($iface -eq "http") { $notOk = @(@{ match_phrase = @{ "envoy.status" = "200" } }) }
    else { $notOk = @(@{ match_phrase = @{ "envoy.grpc_status" = "OK" } }) }

    # failures
    $fail = Query @{ size = 0
        query = @{ bool = @{ filter = $base + @(@{ range = @{ "@timestamp" = @{ gte = $from; lte = $to } } }); must_not = $notOk } }
        aggs = @{ first = @{ min = @{ field = "@timestamp" } }; last = @{ max = @{ field = "@timestamp" } } } }
    # last request that went to B before the stop
    $lastB = Query @{ size = 0
        query = @{ bool = @{ filter = $base + @(@{ match_phrase = @{ replica = "B" } }, @{ range = @{ "@timestamp" = @{ gte = $from; lte = (Iso $stop 0) } } }) } }
        aggs = @{ last = @{ max = @{ field = "@timestamp" } } } }
    # first request answered by B after the restart
    $firstB = Query @{ size = 0
        query = @{ bool = @{ filter = $base + @(@{ match_phrase = @{ replica = "B" } }, @{ range = @{ "@timestamp" = @{ gte = (Iso $start 0); lte = $to } } }) } }
        aggs = @{ first = @{ min = @{ field = "@timestamp" } } } }

    $report += "[$iface]"
    $report += "  B stopped at            $stop UTC"
    $report += "  B started at            $start UTC"
    $report += "  last request to B       " + (Hms $lastB.aggregations.last.value_as_string)
    $report += "  failed requests         " + $fail.hits.total.value
    $report += "  first failure           " + (Hms $fail.aggregations.first.value_as_string)
    $report += "  last failure            " + (Hms $fail.aggregations.last.value_as_string)
    $report += "  B answers again at      " + (Hms $firstB.aggregations.first.value_as_string)
}
$report | Tee-Object -FilePath "$out\failure-detail.txt"
