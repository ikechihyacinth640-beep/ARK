#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
ctx="${ARK_CONTEXT_TOKENS:-4096}"
case "$ctx" in 2048|4096|8192) ;; *) echo 'ARK_CONTEXT_TOKENS must be 2048, 4096 or 8192' >&2; exit 2;; esac
exec runtime/llama-b13810/llama-server -m models/Nanbeige4.3-3B-Q4_K_M.gguf --host 127.0.0.1 --port 8080 -t 2 -tb 2 -c "$ctx" -np 1 -ngl 0 --jinja
