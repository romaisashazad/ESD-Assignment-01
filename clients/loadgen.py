"""Fixed-rate load generator for Assignment 3 (open loop).

It sends one request every 1/RATE seconds for DURATION seconds. It does NOT wait for a
reply before sending the next one: each request runs in its own thread, so a slow replica
cannot slow the sending down. At the end it prints the rate, requests sent, successes,
failures and the client-side p50/p95 (measured from send to reply, on the client).

Test operations (both are safe to repeat, so the test does not fill the database):
  http : GET /v1/qr-codes/{id}             (read-only; the QR code is created once at the start)
  grpc : CreateQrCode with the same idempotency key and text every time, so after the first
         call it is an idempotent replay (the service returns the stored QR code, writes nothing).

gRPC uses ONE channel (one connection) for every call, like a real client.

Usage:
  python loadgen.py --interface http --rate 20 --duration 60
  python loadgen.py --interface grpc --rate 20 --duration 60
Needs PYTHONPATH to include services/grpc-service (for qr_pb2) when --interface grpc.
"""
import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests

BASE = os.environ.get("QR_BASE_URL", "http://localhost:5000")
TARGET = os.environ.get("GRPC_TARGET", "localhost:50051")
SEED_TEXT = "a3-load-seed"
SEED_KEY = "a3-load-seed"


def percentile(sorted_values, q):
    if not sorted_values:
        return float("nan")
    k = max(0, min(len(sorted_values) - 1, int(round(q * (len(sorted_values) - 1)))))
    return sorted_values[k]


def make_http_task(timeout):
    session = requests.Session()
    adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=512)
    session.mount("http://", adapter)
    seed = session.post(f"{BASE}/v1/qr-codes", json={"text": SEED_TEXT},
                        headers={"Idempotency-Key": SEED_KEY}, timeout=timeout)
    seed.raise_for_status()
    url = f"{BASE}/v1/qr-codes/{seed.json()['id']}"

    def task():
        r = session.get(url, timeout=timeout)
        return r.status_code == 200, str(r.status_code)
    return task


def make_grpc_task(timeout):
    import grpc
    import qr_pb2
    import qr_pb2_grpc
    # one connection for the whole run; client-side retries are switched OFF (Part D rule)
    channel = grpc.insecure_channel(TARGET, options=[("grpc.enable_retries", 0)])
    stub = qr_pb2_grpc.QRServiceStub(channel)
    request = qr_pb2.CreateQrCodeRequest(text=SEED_TEXT, idempotency_key=SEED_KEY)
    stub.CreateQrCode(request, timeout=timeout)  # seed: creates it the first time

    def task():
        try:
            stub.CreateQrCode(request, timeout=timeout)
            return True, "OK"
        except grpc.RpcError as e:
            return False, e.code().name
    return task


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interface", choices=["http", "grpc"], required=True)
    ap.add_argument("--rate", type=float, default=20, help="requests per second")
    ap.add_argument("--duration", type=float, default=60, help="seconds")
    ap.add_argument("--timeout", type=float, default=5, help="per-request timeout, seconds")
    args = ap.parse_args()

    task = make_http_task(args.timeout) if args.interface == "http" else make_grpc_task(args.timeout)
    total = int(args.rate * args.duration)
    latencies, outcomes = [], {}
    lock = threading.Lock()

    def one():
        t0 = time.perf_counter()
        try:
            ok, label = task()
        except Exception as e:  # connection error, timeout, and so on
            ok, label = False, type(e).__name__
        dt = time.perf_counter() - t0
        with lock:
            latencies.append(dt)
            outcomes[label] = outcomes.get(label, 0) + 1
            if ok:
                outcomes["_ok"] = outcomes.get("_ok", 0) + 1

    pool = ThreadPoolExecutor(max_workers=max(64, int(args.rate * args.timeout) + 16))
    started_at = datetime.now(timezone.utc)
    start = time.perf_counter()
    for i in range(total):
        delay = start + i / args.rate - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
        pool.submit(one)          # send now, do not wait for the reply
    send_seconds = time.perf_counter() - start
    pool.shutdown(wait=True)      # now wait for the replies still on the way
    ended_at = datetime.now(timezone.utc)

    successes = outcomes.pop("_ok", 0)
    failures = len(latencies) - successes
    lat = sorted(latencies)
    summary = {
        "interface": args.interface, "target_rate_rps": args.rate, "duration_s": args.duration,
        "actual_send_rate_rps": round(total / send_seconds, 2) if send_seconds else None,
        "requests_sent": total, "successes": successes, "failures": failures,
        "client_p50_ms": round(percentile(lat, 0.50) * 1000, 1),
        "client_p95_ms": round(percentile(lat, 0.95) * 1000, 1),
        "outcomes": outcomes,
        "started_at_utc": started_at.strftime("%H:%M:%S"), "ended_at_utc": ended_at.strftime("%H:%M:%S"),
    }
    print(json.dumps(summary, indent=2))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
