# After part-d.ps1: read the Envoy access logs in Elasticsearch for the B stop/start test and show
#   first and last failure, when B last answered before the outage, when B answers again,
#   and the failures per second.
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
    $from = Iso $run.started_at_utc -3
    $to = Iso $run.ended_at_utc 5
    $range = @{ range = @{ "@timestamp" = @{ gte = $from; lte = $to } } }
    $base = @(@{ match_phrase = @{ "service.name" = "envoy" } }, @{ match_phrase = @{ "envoy.interface" = $iface } })
    if ($iface -eq "http") {
        $notOk = @(@{ match_phrase = @{ "envoy.status" = "200" } }, @{ match_phrase = @{ "envoy.status" = "201" } })
    } else {
        $notOk = @(@{ match_phrase = @{ "envoy.grpc_status" = "OK" } })
    }

    $fail = Query @{ size = 0
        query = @{ bool = @{ filter = $base + @($range); must_not = $notOk } }
        aggs = @{ first = @{ min = @{ field = "@timestamp" } }; last = @{ max = @{ field = "@timestamp" } }
                  perSec = @{ date_histogram = @{ field = "@timestamp"; fixed_interval = "1s"; min_doc_count = 1 } } } }
    $firstFail = $fail.aggregations.first.value_as_string
    $lastFail = $fail.aggregations.last.value_as_string

    $lastB = $null; $firstB = $null
    if ($firstFail) {
        $lastB = (Query @{ size = 0
            query = @{ bool = @{ filter = $base + @(@{ match_phrase = @{ replica = "B" } }, @{ range = @{ "@timestamp" = @{ gte = $from; lte = $lastFail } } }) } }
            aggs = @{ last = @{ max = @{ field = "@timestamp" } } } }).aggregations.last.value_as_string
        $firstB = (Query @{ size = 0
            query = @{ bool = @{ filter = $base + @(@{ match_phrase = @{ replica = "B" } }, @{ range = @{ "@timestamp" = @{ gt = $lastFail; lte = $to } } }) } }
            aggs = @{ first = @{ min = @{ field = "@timestamp" } } } }).aggregations.first.value_as_string
    }
    $perSec = ($fail.aggregations.perSec.buckets | ForEach-Object { "{0}={1}" -f (Hms $_.key_as_string).Substring(0, 8), $_.doc_count }) -join "  "

    $report += "[$iface]"
    $report += "  last request answered by B   " + (Hms $lastB)
    $report += "  failed requests              " + $fail.hits.total.value
    $report += "  first failure                " + (Hms $firstFail)
    $report += "  last failure                 " + (Hms $lastFail)
    $report += "  B answers again at           " + (Hms $firstB)
    $report += "  failures per second          " + $perSec
}
$report | Tee-Object -FilePath "$out\failure-detail.txt"
