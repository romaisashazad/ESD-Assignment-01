# Links and ports (Assignment 3)

Start the stack first: `docker compose up -d --build`, then `docker compose ps`.

| What | Open this | Notes |
|---|---|---|
| HTTP API (through Envoy) | http://localhost:5000 | Same address as before. Envoy answers, then forwards to a replica. |
| gRPC API (through Envoy) | `localhost:50051` | Not a web page. Use the test client or `grpcurl`. |
| Envoy admin page | http://localhost:9901 | Cluster health at `/clusters`, counters at `/stats`, Prometheus format at `/stats/prometheus`. |
| Prometheus | http://localhost:9090 | Targets: http://localhost:9090/targets (all should be UP). Query page: http://localhost:9090/graph |
| Grafana | http://localhost:3001 | Login admin / admin. Dashboard: "QR Service Dashboard" and, for Assignment 3, "A3 Load Balancing". |
| Kibana | http://localhost:5601 | Discover page for log searches. Data view: `qr-service-logs-*`. |
| Elasticsearch | http://localhost:9200 | Quick check: http://localhost:9200/_cat/indices?v |
| Node Exporter | http://localhost:9100/metrics | Reports on the computer itself. |

The three replicas (A = `qr-app-1`, B = `qr-app-2`, C = `qr-app-3`) are **not** published to the host on purpose, so nothing can reach them except through Envoy. Prometheus reaches them directly inside the Docker network.

Useful commands:

```powershell
docker compose ps
docker logs qr-app-1 --tail 5      # replica A
docker logs qr-app-2 --tail 5      # replica B
docker logs envoy --tail 5
```
