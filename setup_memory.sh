#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
.venv/bin/pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu 'torch==2.16.0+cpu'
.venv/bin/pip install --no-cache-dir -r requirements-memory.txt
.venv/bin/pip check
