#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

OUT=/mnt/shared/wheels
mkdir -p "$OUT"

python3 -m conda_to_wheel.conda_to_wheel \
    --channel ocdb \
    --package ocdb-client \
    -o "$OUT"

python3 -m conda_to_wheel.packages.j6s \
    --subdir linux-64 \
    -o "$OUT" \
    --allow-unverified-binary

printf '\nGenerated wheels:\n'
ls -lh "$OUT"/*whl

printf '\nWARNING: j6s native dependencies are UNVERIFIED. Check with ldd before production use.\n'