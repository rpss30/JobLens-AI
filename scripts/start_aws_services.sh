#!/usr/bin/env bash

set -uo pipefail

api_pid=""

shutdown() {
    trap - EXIT INT TERM

    if [[ -n "${api_pid}" ]]; then
        kill -TERM "${api_pid}" 2>/dev/null || true
    fi

    wait "${api_pid}" 2>/dev/null || true
}

trap shutdown EXIT INT TERM

uvicorn src.api.main:app \
    --host 0.0.0.0 \
    --port 8000 &
api_pid="$!"

wait "${api_pid}"
