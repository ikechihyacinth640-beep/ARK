#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3.12 -m venv --without-pip .venv
python3.12 -m pip --python .venv/bin/python install --no-cache-dir pip -r requirements-agents.txt
.venv/bin/playwright install --with-deps chromium
