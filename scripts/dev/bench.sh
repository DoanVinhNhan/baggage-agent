#!/usr/bin/env bash
# Chạy từ bất kỳ thư mục nào. Mặc định dùng 30 câu, BM25 và model trong .env.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
if [[ -f .env ]]; then
    exec uv run --env-file .env python scripts/dev/bench.py "$@"
fi
exec uv run python scripts/dev/bench.py "$@"
