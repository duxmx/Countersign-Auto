#!/bin/sh
# First start: create the database, the demo principals and the synthetic
# requests, and print the demo keys once. Later starts keep the database.
set -eu

if [ ! -f "$COUNTERSIGN_DB" ]; then
    keys="$(python -m countersign init --with-demo-principals)"
    printf '%s\n' "$keys"
    COUNTERSIGN_AGENT_API_KEY="$(printf '%s\n' "$keys" | sed -n 's/^agent (agent): //p')" \
        python -m countersign demo
    echo "Sign in at http://localhost:8000/ with the reviewer key above."
fi

exec python -m countersign web --container
