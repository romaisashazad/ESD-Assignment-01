"""A3 Part D: a fixed delay that can be switched on for ONE replica while it runs.

The delay lives in a small file inside the container (/tmp/a3_delay_ms). Every HTTP
request and every gRPC call reads it, so changing the file takes effect immediately
and needs no restart. No file, or 0, means no delay. Health checks and /metrics
are never delayed, so the delay only slows the traffic that Envoy balances.
"""
import time

DELAY_FILE = "/tmp/a3_delay_ms"


def current_delay_seconds():
    try:
        with open(DELAY_FILE) as f:
            return max(0, int(f.read().strip() or 0)) / 1000.0
    except (OSError, ValueError):
        return 0.0


def apply_delay():
    d = current_delay_seconds()
    if d > 0:
        time.sleep(d)
