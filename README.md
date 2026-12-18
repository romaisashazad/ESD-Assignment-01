# QR Service: Observability (A1), then HTTP API, gRPC and Metrics (A2)

A Flask service that turns text or a URL into a QR code, plus a gRPC version of the same operation, with Prometheus metrics, structured JSON logs and a monitoring stack (Prometheus, Grafana, Node Exporter, Filebeat, Elasticsearch, Kibana). The Assignment 1 report is `REPORT.pdf`; the Assignment 2 report is `REPORT-A2.pdf`. **Assignment 3** (three replicas behind Envoy, load balancing policies, health checks) is described in the next section; its report is `REPORT-A3.pdf`.

## Requirements

- Docker Desktop, with at least 4 GB of memory for Docker (Elasticsearch needs about 1 GB).
- PowerShell (tested on Windows 11 with the WSL2 backend). No local Python is needed: tests and clients run in temporary containers.

## Start

```powershell
docker compose up -d --build
docker compose ps        # 10 containers should be Up: qr-app-1/2/3, envoy, prometheus, grafana, node-exporter, elasticsearch, kibana, filebeat
```

| Service | URL / port |
|---|---|
| HTTP QR service | http://localhost:5000 |
| gRPC QR service | localhost:50051 |
| Envoy admin (cluster health, stats) | http://localhost:9901/clusters |
| Prometheus | http://localhost:9090 (targets: 3 qr-service, 3 qr-grpc-service, envoy, node-exporter) |
| Grafana | http://localhost:3001 (admin / admin; the dashboard loads automatically) |
| Kibana | http://localhost:5601 |
| Elasticsearch | http://localhost:9200 |

**Kibana setup (one time):** **Stack Management → Saved objects → Import**, choose `telemetry/kibana/saved-objects.ndjson`.

## Assignment 3: load balancing and observability

Three identical replicas (A = `qr-app-1`, B = `qr-app-2`, C = `qr-app-3`) run behind **Envoy**, the only entry point (HTTP on 5000, gRPC on 50051). Each replica is one container image that runs both the Flask HTTP service and the gRPC service. The replicas are not published to the host.

```
 client ──HTTP :5000──►┐                      ┌─► replica A  (HTTP 5000, gRPC 50051, /metrics 5000 and 8000)
 client ──gRPC :50051─►├─► Envoy ─ policy ───►├─► replica B
                       │  (JSON access log)   └─► replica C
                       │                              │ shared SQLite volume qr-data (QR codes, idempotency records)
 Prometheus ── scrapes A, B, C and Envoy:9901 directly (not through Envoy's balanced route)
 Filebeat ──► Elasticsearch ──► Kibana   (Envoy access log + replica logs, joined on request.id)
```

**Shared and per-replica state**

| State | Where it lives | Why it matters |
|---|---|---|
| QR code records | Shared SQLite file on volume `qr-data` | Any replica can serve a read for a QR code another replica created. |
| Idempotency records | Same shared database | A retry with the same `Idempotency-Key` returns the stored result even if it lands on a different replica, so duplicates are still prevented. If this were per-replica memory, a retry that reached another replica would create a second QR code. |
| Rate-limit counters | **Per replica, in memory** (sliding window per client IP) | The effective limit is multiplied by the number of replicas the client is spread across (30 per 10 s becomes up to 90). A shared store (for example Redis) would be needed for one exact global limit. |

The replica identifier appears as `replica` in every JSON log line, as the metric `qr_replica_info{replica}`, as the HTTP response header `X-Replica` and as the gRPC initial metadata `x-replica`. Prometheus also adds a `replica` label per scrape target. Envoy creates `x-request-id` for every request; the replicas log it as `request.id`, so one Kibana search on a request ID returns the Envoy event and the replica's event together.

### Run it

```powershell
docker compose up -d --build
docker compose ps
```

Links and ports: `docs/LINKS.md`. Dashboard: Grafana, **A3 Load Balancing** (exported file: `telemetry/grafana/dashboards/a3-load-balancing.json`). Prometheus uses a 1-minute window for rates and p50/p95.

**Choose the Envoy policy** (the script recreates Envoy so the new file is always loaded):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\envoy-mode.ps1 -Mode a-only          # Parts A and B baseline: everything to A
powershell -ExecutionPolicy Bypass -File .\scripts\envoy-mode.ps1 -Mode rr              # Part C: equal round robin over A, B, C
powershell -ExecutionPolicy Bypass -File .\scripts\envoy-mode.ps1 -Mode weighted        # weights 2:1:1
powershell -ExecutionPolicy Bypass -File .\scripts\envoy-mode.ps1 -Mode least-request   # least request
powershell -ExecutionPolicy Bypass -File .\scripts\envoy-mode.ps1 -Mode health          # round robin + active health checks
```

The Envoy files are generated from `envoy-a-only.yaml` by `telemetry/envoy/generate.py` (`python generate.py`). Health check settings: HTTP `GET /health` on port 5000, interval 2 s, timeout 1 s, 2 failures to mark unhealthy, 2 successes to mark healthy; DNS refresh 30 s so the health check, not Docker DNS, removes a stopped replica. The gRPC listener uses `codec_type: HTTP2`, so Envoy balances each call.

**Fixed-rate test client** (open loop: it sends on schedule and does not wait for replies; retries are off). The HTTP operation is `GET /v1/qr-codes/{id}`; the gRPC operation is `CreateQrCode` replayed with the same idempotency key (a read of the stored result).

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\loadgen.ps1 -Interface http -Rate 20 -Duration 60
powershell -ExecutionPolicy Bypass -File .\scripts\loadgen.ps1 -Interface grpc -Rate 20 -Duration 60
```

It prints target and actual rate, requests sent, successes, failures and client p50/p95 as JSON.

### Experiments (Part D)

All experiments, both interfaces, in one go (about 15 minutes; results are written to `docs\results\`):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\part-d.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\failure-detail.ps1     # removal and recovery timing from the Envoy logs
```

By hand, if you want to repeat one experiment:

```powershell
# Weighted 2:1:1
envoy-mode.ps1 -Mode weighted ; loadgen.ps1 -Interface http -Rate 20 -Duration 60

# Slow replica: add a 300 ms delay to B, run round robin, then least request, then remove the delay
.\scripts\delay.ps1 -Replica B -Ms 300
envoy-mode.ps1 -Mode rr             ; loadgen.ps1 -Interface http -Rate 20 -Duration 60
envoy-mode.ps1 -Mode least-request  ; loadgen.ps1 -Interface http -Rate 20 -Duration 60
.\scripts\delay.ps1 -Replica B -Ms 0

# Failure and recovery: start the load (90 s) in one window, and in another window run
envoy-mode.ps1 -Mode health
.\scripts\fail-b.ps1 -StopAfter 20 -DownFor 30     # docker stop qr-app-2, then docker start qr-app-2
```

**Recovery to normal** after any experiment:

```powershell
.\scripts\delay.ps1 -Replica B -Ms 0
docker start qr-app-1 qr-app-2 qr-app-3
powershell -ExecutionPolicy Bypass -File .\scripts\envoy-mode.ps1 -Mode rr
```

(Use `docker compose down`, never `down -v`, unless you want to delete the stored metrics and logs.)

The delay works through a file inside the container (`/tmp/a3_delay_ms`, read on every request or call by `services/common/delay.py`), so it can be switched on and off without a restart. Health checks and `/metrics` are never delayed.

**Log search (Kibana → Discover, data view `qr-service-logs`):** `request.id:"<id>" and (service.name:"qr-service" or (service.name:"envoy" and envoy.interface:"http"))` for HTTP, and the same with `qr-grpc-service` and `envoy.interface:"grpc"` for gRPC. If the data view is missing, create it with index pattern `qr-service-logs-*` and time field `@timestamp`.

## HTTP API

Full description in `openapi/openapi.yaml` (import it into Postman, or use any OpenAPI tool).

| Method and path | Purpose | Success | Errors |
|---|---|---|---|
| `POST /v1/qr-codes` | Create a QR code (JSON body `{"text": "..."}`) | `201` + `Location` | `400` `413` `415` `422` `429` |
| `GET /v1/qr-codes/{id}` | Download the PNG | `200` `image/png` | `404` |
| `POST /generate` | Deprecated: PNG directly, nothing stored | `200` | `400` `415` |
| `GET /health`, `GET /metrics` | Liveness, Prometheus metrics | `200` | |

All errors use one format: `{"error": {"code": "...", "message": "...", "request_id": "..."}}`.

- **Idempotency:** send an `Idempotency-Key` header. Repeating the request with the same key and text returns the same QR code (`Idempotent-Replayed: true`) and creates nothing new. The same key with different text gives `422`.
- **Rate limit:** 30 requests per 10 seconds per client IP on `POST /v1/qr-codes`. Over the limit gives `429` with a `Retry-After` header (seconds until the next call is allowed). The counts are kept in memory in one process.

```powershell
curl.exe -i -X POST http://localhost:5000/v1/qr-codes -H "Content-Type: application/json" -H "Idempotency-Key: demo-1" -d '{\"text\":\"https://example.com\"}'
curl.exe -D headers.txt http://localhost:5000/v1/qr-codes/<id from the response> -o qr.png
```

## gRPC service

`services/proto/qr.proto` defines `QRService.CreateQrCode` (same operation as `POST /v1/qr-codes`). `services/grpc-service/server.py` runs in its own container, imports the same business rules (`services/common/qrcore.py`) and writes to the same SQLite file (volume `qr-data`), so an HTTP `GET` can fetch a QR code created over gRPC. Error mapping: HTTP 400 is `INVALID_ARGUMENT`, 422 is `FAILED_PRECONDITION`, 404 is `NOT_FOUND`.

Regenerate the Python code (generated files are committed):

```powershell
docker run --rm -v "${PWD}/services:/s" -w /s python:3.12-slim sh -c "pip install -q --root-user-action=ignore --disable-pip-version-check grpcio-tools==1.66.2 && python -m grpc_tools.protoc -I proto --python_out=grpc-service --grpc_python_out=grpc-service proto/qr.proto"
```

Call-path diagram: `docs/call-paths.png`. The request ID travels as the `X-Request-ID` header (HTTP) and the `x-request-id` metadata (gRPC); both services log it as `request.id`, so one Kibana search (`request.id:"<id>"`) finds both.

## Python callers (run in temporary containers)

```powershell
# Reliability client: timeout, retry with backoff, circuit breaker. Modes: success | retry | breaker | ratelimit
docker run --rm -e QR_BASE_URL=http://host.docker.internal:5000 -e PYTHONDONTWRITEBYTECODE=1 -v "${PWD}/clients:/clients" -w /clients python:3.12-slim sh -c "pip install -q --root-user-action=ignore --disable-pip-version-check -r requirements.txt && python -u demo_reliability.py retry"

# One success and one failure through HTTP and through gRPC (same request ID)
docker run --rm -e QR_BASE_URL=http://host.docker.internal:5000 -e GRPC_TARGET=host.docker.internal:50051 -e PYTHONPATH=/grpc -e PYTHONDONTWRITEBYTECODE=1 -v "${PWD}/clients:/clients" -v "${PWD}/services/grpc-service:/grpc" -w /clients python:3.12-slim sh -c "pip install -q --root-user-action=ignore --disable-pip-version-check -r requirements.txt -r /grpc/requirements.txt && python -u compare_http_grpc.py"
```

Client settings: timeout 1 s, 3 attempts, back-off 0.2 s then 0.4 s (plus up to 50% jitter), breaker opens after 3 failures in a row and stays open 10 s. The gRPC client uses a 2 s deadline.

## Tests

```powershell
# HTTP API (19 tests)
docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "${PWD}/services:/app/services" -v "${PWD}/openapi:/app/openapi" -w /app/services/qr-service python:3.12-slim sh -c "pip install -q --root-user-action=ignore --disable-pip-version-check -r requirements.txt pytest pyyaml jsonschema && python -m pytest tests -v -p no:cacheprovider"

# gRPC (6 tests)
docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "${PWD}/services:/app/services" -w /app/services/grpc-service python:3.12-slim sh -c "pip install -q --root-user-action=ignore --disable-pip-version-check -r requirements.txt qrcode==7.4.2 Pillow==10.4.0 pytest && python -m pytest tests -v -p no:cacheprovider"
```

Load tests and traffic for the dashboard:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\load-test.ps1 -Minutes 1
docker run --rm -d --name traffic -e QR_BASE_URL=http://host.docker.internal:5000 -e GRPC_TARGET=host.docker.internal:50051 -e PYTHONPATH=/grpc -e PYTHONDONTWRITEBYTECODE=1 -v "${PWD}/clients:/clients" -v "${PWD}/services/grpc-service:/grpc" -w /clients python:3.12-slim sh -c "pip install -q --root-user-action=ignore --disable-pip-version-check -r requirements.txt -r /grpc/requirements.txt && python -u traffic.py 15"
```

## Metrics

Both services expose Prometheus metrics (HTTP on `:5000/metrics`, gRPC on `:8000/metrics`). The Grafana dashboard (`telemetry/grafana/dashboards/qr-service.json`) shows HTTP and gRPC calls and error rate by status, gRPC p50/p95 latency (5-minute window), the duration histogram, in-flight calls and idempotent replays. Each new metric is described in `REPORT-A2.pdf`.

Local-only test tools without authentication: `/admin/fault` (slow-request fault) and `/demo` (cardinality demo):

```powershell
Invoke-RestMethod -Method Post http://localhost:5000/admin/fault -ContentType "application/json" -Body '{"every_n":5,"delay_ms":500}'
Invoke-RestMethod -Method Post http://localhost:5000/admin/fault -ContentType "application/json" -Body '{"every_n":0,"delay_ms":0}'
```

## Clean up

```powershell
docker compose down      # stop, keep stored metrics, logs and QR codes
docker compose down -v   # stop and delete ALL stored data (cannot be undone)
```

After `down -v`, the Grafana dashboard comes back on the next start, but the Kibana saved objects must be imported again.

## Reused work

The gRPC structure follows the course gRPC workshop notes (`GRPC.md`). The three-replica layout, Envoy configuration and load tests are new in Assignment 3; the metrics, logging, Kibana and Grafana setup are reused from Assignments 1 and 2. The observability stack, request-ID logging and fault injection come from Assignment 1 (earlier commits in this repository).
