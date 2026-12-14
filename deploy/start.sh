#!/bin/sh
# Start HydraDB on the baked store, then the web app. HydraDB listens on localhost only.
set -e
[ -f /srv/hydradb/auth-token ] || head -c 24 /dev/urandom | base64 | tr -d '\n' > /srv/hydradb/auth-token
CLOUD_PROVIDER=local LOCAL_PATH=/srv/hydradb/store GRAPH_NAMESPACE=default GRAPH_ID=default \
GRAPH_CELL_ID=cell-0 GRAPH_CELLS=cell-0 GRAPH_NODE_ID=node-0 \
GRAPH_ADVERTISED_BOLT_ADDR=127.0.0.1:7687 GRAPH_BOLT_NODE_ADDRESSES=node-0=127.0.0.1:7687 \
GRAPH_AUTH_TOKEN_FILE=/srv/hydradb/auth-token GRAPH_ALLOW_PLAINTEXT=true RUST_LOG=warn \
/usr/local/bin/graph-node &
exec /opt/venv/bin/uvicorn elenchos.app:app --host 0.0.0.0 --port "${PORT:-10000}" --workers 1
