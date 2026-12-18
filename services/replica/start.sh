#!/bin/bash
# One replica = two programs in one container:
#   server.py -> gRPC on 50051, metrics on 8000
#   app.py    -> HTTP on 5000 (its own metrics at /metrics)
# If either program stops, the container stops, so Docker restarts the whole replica.
# Work out A, B or C from the container name (qr-app-1 -> A, qr-app-2 -> B, qr-app-3 -> C).
# Docker can tell us our own name by reverse DNS. If that fails, fall back to the hostname.
export REPLICA_ID=$(python - <<'PY'
import socket
try:
    name = socket.gethostbyaddr(socket.gethostbyname(socket.gethostname()))[0]
    n = int(name.split(".")[0].rsplit("-", 1)[1])
    print("ABCDEFGH"[n - 1])
except Exception:
    print(socket.gethostname())
PY
)
echo "replica id: $REPLICA_ID"
python -u server.py &
python -u app.py &
wait -n
exit $?
