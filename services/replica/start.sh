#!/bin/bash
# One replica = two programs in one container:
#   server.py -> gRPC on 50051, metrics on 8000
#   app.py    -> HTTP on 5000 (its own metrics at /metrics)
# If either program stops, the container stops, so Docker restarts the whole replica.
# Work out A, B or C. Docker's DNS knows the containers as qr-app-1, qr-app-2, qr-app-3.
# Each replica looks up those names and finds the one whose address is its own.
export REPLICA_ID=$(python - <<'PY'
import socket
me = socket.gethostbyname(socket.gethostname())
answer = socket.gethostname()
for n in range(1, 9):
    try:
        if socket.gethostbyname(f"qr-app-{n}") == me:
            answer = "ABCDEFGH"[n - 1]
            break
    except OSError:
        pass
print(answer)
PY
)
echo "replica id: $REPLICA_ID"
python -u server.py &
python -u app.py &
wait -n
exit $?
