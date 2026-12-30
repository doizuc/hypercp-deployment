export RAY_AUTH_MODE=disabled
echo $(pwd)
../.venv/bin/ray start \
    --head \
    --node-ip-address="127.0.0.1" \
    --port=6379 \
    --dashboard-host=0.0.0.0 \
    --dashboard-port=8265 \
    --ray-client-server-port=10001 \
    --object-manager-port=60000 \
    --node-manager-port=60001 \
    --min-worker-port=60002 \
    --max-worker-port=61000 \
    --runtime-env-agent-port=61001 \
    --dashboard-agent-grpc-port=61002 \
    --dashboard-agent-listen-port=61003 \
    --metrics-export-port=8080 \
    --num-cpus=12 \
    --block