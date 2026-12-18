from flask import Flask, request, send_file, jsonify, Response, g
import qrcode
import io
import time
import json
import logging
import sys
import uuid
import threading
import os
from prometheus_client import Counter, Gauge, Histogram, Summary, generate_latest, CONTENT_TYPE_LATEST
import math
from collections import deque
from werkzeug.exceptions import HTTPException

from common import qrcore
from common.delay import apply_delay

# Which replica is this? start.sh sets REPLICA_ID to A, B or C.
REPLICA = os.environ.get("REPLICA_ID", "unknown")

app = Flask(__name__)

app.config["MAX_CONTENT_LENGTH"] = 16 * 1024  # bodies over 16 KB get a 413 error
# --- Request IDs (Fix 1) ---
# Use the client's X-Request-ID if it sent one, otherwise generate a new one.
# The ID is returned in the response header so the client can quote it.
@app.before_request
def assign_request_id():
    g.request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    # A3: time every request and count the ones in progress (not the Prometheus scrape itself).
    g.start = time.time()
    g.counted = request.path != "/metrics"
    if g.counted:
        http_in_flight.inc()
        if request.path != "/health":
            apply_delay()  # A3 Part D: optional fixed delay on this replica (counted in the timers)

@app.after_request
def after(resp):
    resp.headers["X-Request-ID"] = g.request_id
    resp.headers["X-Replica"] = REPLICA  # lets Envoy log which replica answered
    if getattr(g, "counted", False):
        g.counted = False
        http_in_flight.dec()
        route_ = request.url_rule.rule if request.url_rule else "unmatched"
        http_request_duration_seconds.labels(method=request.method, route=route_).observe(
            time.time() - g.start)
    if request.path != "/metrics":
        route = request.url_rule.rule if request.url_rule else "unmatched"
        http_requests_total.labels(method=request.method, route=route,
                                   status=str(resp.status_code)).inc()
    return resp


# --- Structured JSON logger ---
logger = logging.getLogger("qr-service")
logger.setLevel(logging.INFO)
handler = logging.StreamHandler(sys.stdout)
logger.addHandler(handler)
logger.propagate = False

# Fix 2b: silence Werkzeug's plain-text access log (one line per request,
# including every Prometheus scrape of /metrics). Only real errors are kept.
logging.getLogger("werkzeug").setLevel(logging.ERROR)


def log_event(level, message, **fields):
    entry = {
        "@timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z",
        "service.name": "qr-service",
        "replica": REPLICA,
        "log.level": level,
        "message": message,
    }
    entry.update(fields)
    logger.info(json.dumps(entry))


# --- Metrics ---

# Business metric. "kind" has only two possible values (url / text),
# so it adds just two time series.
qr_generated_total = Counter(
    "qr_generated_total",
    "Total number of QR codes generated",
    ["kind"]
)

qr_generation_errors_total = Counter(
    "qr_generation_errors_total",
    "Total number of failed QR generation requests",
    ["reason"]
)

qr_in_progress = Gauge(
    "qr_in_progress",
    "Number of QR generation requests currently in progress"
)

qr_generation_duration_seconds = Histogram(
    "qr_generation_duration_seconds",
    "Time taken to generate a QR code, in seconds",
       buckets=[0.005, 0.01, 0.02, 0.03, 0.04, 0.05, 0.075, 0.1, 0.15, 0.2,
            0.3, 0.4, 0.5, 0.55, 0.6, 0.75, 1, 2.5]
)

qr_generation_duration_summary = Summary(
    "qr_generation_duration_summary_seconds",
    "Summary of QR code generation duration, in seconds"
)

# Part E: 1 while fault injection is switched on, 0 otherwise.
# Lets the dashboard show exactly when the fault was active.
qr_fault_injection_active = Gauge(
    "qr_fault_injection_active",
    "1 if the Part E slow-request fault is switched on, else 0"
)

# Fix 6: create every label combination up front so each series exists at 0.
# Without this, a series only appears after its first increment, and panels
# show "No data" instead of 0.
for k in ("url", "text"):
    qr_generated_total.labels(kind=k)
for r in qrcore.ERROR_CODES + ("internal_error",):
    qr_generation_errors_total.labels(reason=r)
# A2: every HTTP response by method, route template and status (bounded labels).
http_requests_total = Counter("http_requests_total", "HTTP responses by method, route and status",
                              ["method", "route", "status"])
# A3: per-replica view. Active requests and response time, measured inside the replica.
http_in_flight = Gauge("http_in_flight", "HTTP requests being handled right now")
http_request_duration_seconds = Histogram(
    "http_request_duration_seconds", "Time spent handling an HTTP request, in seconds",
    ["method", "route"],
    buckets=[0.005, 0.01, 0.02, 0.03, 0.04, 0.05, 0.075, 0.1, 0.15, 0.2,
             0.3, 0.4, 0.5, 0.75, 1, 2.5, 5, 10])
qr_replica_info = Gauge("qr_replica_info", "Always 1. Says which replica this is.", ["replica"])
qr_replica_info.labels(replica=REPLICA).set(1)
# A2: repeated requests answered from storage because the Idempotency-Key matched.
qr_idempotent_replays_total = Counter(
    "qr_idempotent_replays_total",
    "Requests answered from storage because the Idempotency-Key was already used")
# A2: requests refused by the rate limiter (these never reach the generation code).
qr_rate_limited_total = Counter("qr_rate_limited_total", "Requests rejected with 429")

# --- Errors: one format everywhere ---
STATUS = {"invalid": 400, "conflict": 422, "not_found": 404}


def error_response(status, code, message, headers=None):
    body = {"error": {"code": code, "message": message, "request_id": g.request_id}}
    resp = jsonify(body)
    resp.status_code = status
    for k, v in (headers or {}).items():
        resp.headers[k] = v
    return resp


def service_error_response(e):
    qr_generation_errors_total.labels(reason=e.code).inc()
    status = STATUS[e.category]
    log_event("ERROR", f"Request rejected: {e.code}",
              **{"http.method": request.method, "http.path": request.path,
                 "http.response.status_code": status, "error.code": e.code,
                 "request.id": g.request_id})
    return error_response(status, e.code, e.message)


HTTP_CODES = {404: "not_found", 405: "method_not_allowed", 413: "payload_too_large",
              415: "unsupported_media_type"}


@app.errorhandler(HTTPException)
def handle_http_exception(e):
    code = HTTP_CODES.get(e.code, "http_error")
    extra = {k: v for k, v in e.get_headers() if k == "Allow"}
    return error_response(e.code, code, e.description, extra)


@app.errorhandler(Exception)
def handle_unexpected(e):
    qr_generation_errors_total.labels(reason="internal_error").inc()
    log_event("ERROR", "Unhandled error", **{"http.path": request.path,
              "http.response.status_code": 500, "error.message": str(e),
              "request.id": g.request_id})
    return error_response(500, "internal_error", "Something went wrong on our side.")



# --- Part E: fault injection ---
# Switched on and off at runtime through POST /admin/fault, so the container
# never restarts during the experiment (a restart would reset the counters and
# add a slow cold start, which would muddy the results).
# every_n = 0 means off. Local testing only: a real service must never expose
# an unauthenticated endpoint like this.
fault = {"every_n": 0, "delay_ms": 0}
fault_lock = threading.Lock()
generate_calls = 0



@app.route("/admin/fault", methods=["GET", "POST"])
def admin_fault():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        with fault_lock:
            fault["every_n"] = max(0, int(data.get("every_n", 0)))
            fault["delay_ms"] = max(0, int(data.get("delay_ms", 0)))
            active = fault["every_n"] > 0 and fault["delay_ms"] > 0
            global generate_calls
            generate_calls = 0  # restart the "every Nth" count so experiments are repeatable
        qr_fault_injection_active.set(1 if active else 0)
        log_event("WARN" if active else "INFO",
                  "Fault injection switched " + ("ON" if active else "OFF"),
                  **{"fault.every_n": fault["every_n"],
                     "fault.delay_ms": fault["delay_ms"],
                     "request.id": g.request_id})
    return jsonify(fault), 200


def injected_delay_ms():
    """Return the delay to add to this request (0 for most requests)."""
    global generate_calls
    with fault_lock:
        generate_calls += 1
        n, delay = fault["every_n"], fault["delay_ms"]
        if n > 0 and delay > 0 and generate_calls % n == 0:
            return delay
    return 0


# --- Part E.2: cardinality experiment ---
# DEMO_REQUEST_ID_LABEL=true  -> demo_requests_total gets a request_id label,
#                                so every request creates a NEW time series.
# DEMO_REQUEST_ID_LABEL=false -> the same counter with no labels: one series.
# Capped at 100 unique IDs so the experiment can never grow out of control.
DEMO_LABELLED = os.environ.get("DEMO_REQUEST_ID_LABEL", "false").lower() == "true"
DEMO_MAX_IDS = 100
demo_ids_seen = set()

if DEMO_LABELLED:
    demo_requests_total = Counter(
        "demo_requests_total",
        "Cardinality demo counter, labelled by request_id (BAD practice)",
        ["request_id"]
    )
else:
    demo_requests_total = Counter(
        "demo_requests_total",
        "Cardinality demo counter, no labels (good practice)"
    )


@app.route("/demo", methods=["POST"])
def demo():
    if DEMO_LABELLED:
        with fault_lock:
            if g.request_id not in demo_ids_seen and len(demo_ids_seen) >= DEMO_MAX_IDS:
                return error_response(429, "demo_cap_reached", "cap of 100 unique IDs reached")
            demo_ids_seen.add(g.request_id)
        demo_requests_total.labels(request_id=g.request_id).inc()
    else:
        demo_requests_total.inc()
    return jsonify({"labelled": DEMO_LABELLED, "request_id": g.request_id}), 200


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"}), 200


@app.route("/metrics", methods=["GET"])
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)
# --- A2: rate limiter (sliding window, in memory, per client IP) ---
RATE_LIMIT_MAX = int(os.environ.get("RATE_LIMIT_MAX", "30"))
RATE_LIMIT_WINDOW = float(os.environ.get("RATE_LIMIT_WINDOW", "10"))
_hits = {}
_hits_lock = threading.Lock()


def rate_limit_retry_after(ip):
    """Return None if the call is allowed, else the seconds until the next call is allowed."""
    now = time.monotonic()
    with _hits_lock:
        q = _hits.setdefault(ip, deque())
        while q and q[0] <= now - RATE_LIMIT_WINDOW:
            q.popleft()
        if len(q) >= RATE_LIMIT_MAX:
            return max(1, math.ceil(q[0] + RATE_LIMIT_WINDOW - now))
        q.append(now)
        return None

# --- A2: QR codes as resources ---
def timed_create(text, key):
    """Run the shared create logic with the A1 metrics around it."""
    delay = {"ms": 0}

    def hook():
        # Inside the timed section, so the Part E fault delay still shows up in the histogram.
        delay["ms"] = injected_delay_ms()
        if delay["ms"]:
            time.sleep(delay["ms"] / 1000)

    qr_in_progress.inc()
    start = time.time()
    try:
        record, created = qrcore.create_qr(text, key, on_render=hook)
    finally:
        qr_in_progress.dec()
    duration = time.time() - start
    if created:
        qr_generation_duration_seconds.observe(duration)
        qr_generation_duration_summary.observe(duration)
        qr_generated_total.labels(kind=record.kind).inc()
    else:
        qr_idempotent_replays_total.inc()
    return record, created, duration, delay["ms"]


def read_text_from_body():
    if not request.is_json:
        return None, error_response(415, "unsupported_media_type",
                                    "Send the body as JSON with Content-Type: application/json.")
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        qr_generation_errors_total.labels(reason="invalid_json").inc()
        return None, error_response(400, "invalid_json", "The body must be a JSON object.")
    return data.get("text"), None


@app.route("/v1/qr-codes", methods=["POST"])
def create_qr_code():
    retry_after = rate_limit_retry_after(request.remote_addr)
    if retry_after is not None:
        qr_rate_limited_total.inc()
        log_event("WARN", "Rate limit exceeded",
                  **{"http.method": "POST", "http.path": "/v1/qr-codes",
                     "http.response.status_code": 429, "retry_after.s": retry_after,
                     "request.id": g.request_id})
        return error_response(429, "rate_limited",
                              f"Too many requests. Try again in {retry_after} s.",
                              {"Retry-After": str(retry_after)})
    text, err = read_text_from_body()
    if err:
        return err
    try:
        record, created, duration, delay = timed_create(text, request.headers.get("Idempotency-Key"))
    except qrcore.ServiceError as e:
        return service_error_response(e)

    fields = {"http.method": "POST", "http.path": "/v1/qr-codes",
              "http.response.status_code": 201, "duration.ms": round(duration * 1000, 2),
              "request.id": g.request_id, "qr.kind": record.kind, "qr.id": record.id,
              "text.length": record.text_length, "idempotent.replay": not created}
    if delay:
        fields["fault.delay_ms"] = delay
    log_event("INFO", "QR code created" if created else "QR code returned (idempotent replay)",
              **fields)

    resp = jsonify({"id": record.id, "kind": record.kind, "text_length": record.text_length,
                    "created_at": record.created_at, "image_url": f"/v1/qr-codes/{record.id}"})
    resp.status_code = 201
    resp.headers["Location"] = f"/v1/qr-codes/{record.id}"
    if not created:
        resp.headers["Idempotent-Replayed"] = "true"
    return resp

@app.route("/v1/qr-codes/<qr_id>", methods=["GET"])
def get_qr_code(qr_id):
    try:
        record = qrcore.get_qr(qr_id)
    except qrcore.ServiceError as e:
        return service_error_response(e)
    resp = send_file(io.BytesIO(record.png), mimetype="image/png")
    # A stored code never changes, so clients and caches may keep it.
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp

# --- Old endpoint, kept so existing callers still work ---
@app.route("/generate", methods=["POST"])
def generate():
    """Deprecated: use POST /v1/qr-codes. Same rules, but nothing is stored."""
    text, err = read_text_from_body()
    if err:
        return err
    try:
        qrcore.validate_text(text)
        qr_in_progress.inc()
        start = time.time()
        try:
            png = qrcore.render_png(text)
            delay = injected_delay_ms()
            if delay:
                time.sleep(delay / 1000)
        finally:
            qr_in_progress.dec()
        duration = time.time() - start
        qr_generation_duration_seconds.observe(duration)
        qr_generation_duration_summary.observe(duration)
        kind = qrcore.kind_of(text)
        qr_generated_total.labels(kind=kind).inc()
    except qrcore.ServiceError as e:
        return service_error_response(e)
    log_event("INFO", "QR code generated successfully",
              **{"http.method": "POST", "http.path": "/generate",
                 "http.response.status_code": 200, "duration.ms": round(duration * 1000, 2),
                 "request.id": g.request_id, "qr.kind": kind, "text.length": len(text)})
    resp = send_file(io.BytesIO(png), mimetype="image/png")
    resp.headers["Deprecation"] = "true"
    resp.headers["Link"] = '</v1/qr-codes>; rel="successor-version"'
    return resp

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)