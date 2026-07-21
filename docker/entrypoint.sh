#!/bin/sh
# Waits for Postgres to accept connections before starting the app, so the
# FastAPI startup event (which calls Base.metadata.create_all) doesn't crash
# the container on a cold `docker compose up` where the db container is still
# initializing.
set -e

HOST="${DB_WAIT_HOST:-db}"
PORT="${DB_WAIT_PORT:-5432}"

echo "Waiting for database at ${HOST}:${PORT}..."
python - "$HOST" "$PORT" <<'PYEOF'
import socket
import sys
import time

host, port = sys.argv[1], int(sys.argv[2])
deadline = time.time() + 60
while time.time() < deadline:
    try:
        with socket.create_connection((host, port), timeout=2):
            break
    except OSError:
        time.sleep(1)
else:
    print(f"Timed out waiting for {host}:{port}", file=sys.stderr)
    sys.exit(1)
PYEOF
echo "Database is reachable, starting app..."

exec "$@"
