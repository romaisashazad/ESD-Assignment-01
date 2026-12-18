#!/bin/bash
# One replica = two programs in one container:
#   server.py -> gRPC on 50051, metrics on 8000
#   app.py    -> HTTP on 5000 (its own metrics at /metrics)
# If either program stops, the container stops, so Docker restarts the whole replica.
python -u server.py &
python -u app.py &
wait -n
exit $?
