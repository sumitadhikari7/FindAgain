#!/bin/sh
set -eu

if [ -f "$HF_HOME/.ready" ] || [ "${HF_HUB_OFFLINE:-0}" = 1 ]; then
    if ! HF_HUB_OFFLINE=1 python -m demo.prepare "$FINDAGAIN_DEMO_CATALOG_DIR"; then
        [ "${HF_HUB_OFFLINE:-0}" != 1 ] || exit 1
        python -m demo.prepare "$FINDAGAIN_DEMO_CATALOG_DIR"
    fi
else
    python -m demo.prepare "$FINDAGAIN_DEMO_CATALOG_DIR"
fi
touch "$HF_HOME/.ready"

export HF_HUB_OFFLINE=1
exec python -m uvicorn demo.server:app --host 0.0.0.0 --port 8000 --workers 1 \
    --proxy-headers --forwarded-allow-ips '*' --timeout-keep-alive 5 --no-access-log
