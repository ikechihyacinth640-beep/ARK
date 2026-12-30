#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
exec runtime/llama-b13810/llama-server -m models/Nanbeige4.3-3B-Q4_K_M.gguf --host 127.0.0.1 --port 8080 -t 2 -c 2048 -np 1 -ngl 0 --jinja
