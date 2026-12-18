# Screenshots to take for the report

Tick each one as you take it. Save them in `docs/screenshots/` with the file name shown.

## Part A: replicas and routing
- [ ] `a1-compose-ps.png`: `docker compose ps`, showing qr-app-1, qr-app-2, qr-app-3 and envoy all Up.
- [ ] `a2-curl-replica.png`: one `curl.exe -i` request to http://localhost:5000 showing `X-Replica: A` and `X-Request-ID` in the headers.
- [ ] `a3-logs-ab.png`: after 10 requests, `docker logs qr-app-1 --tail 5` (lines present) next to `docker logs qr-app-2 --tail 5` (nothing new). Shows B is idle.
- [ ] `a4-envoy-clusters.png`: http://localhost:9901/clusters, showing the replica A address only.

## Part B: baseline
- [ ] `b1-prom-targets.png`: Prometheus targets page, all UP (A, B, C for HTTP and gRPC, Envoy, node-exporter).
- [ ] `b2-dashboard-http.png` and `b3-dashboard-grpc.png`: the A3 dashboard during the baseline run (time range covering the run).
- [ ] `b4-client-result.png`: the load client's printed summary (rate, sent, successes, failures, client p95).
- [ ] `b5-kibana-http.png` and `b6-kibana-grpc.png`: one search per interface showing the Envoy event and the replica event together.

## Part C: round robin
- [ ] `c1-dashboard.png`: dashboard showing about one third each (HTTP and gRPC).
- [ ] `c2-client-result.png`: client summary.

## Part D: experiments (one set per experiment)
- [ ] Weighted 2:1:1: dashboard and client summary.
- [ ] Least request vs round robin with delay on B: two dashboards and two client summaries.
- [ ] Failure and recovery: dashboard around the stop and restart, `docker compose ps`, client summary.
- [ ] One check of the shares against Envoy's access logs for the same time range.
