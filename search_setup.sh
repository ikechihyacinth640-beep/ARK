#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p .ark-private/searxng
python3 -c 'import pathlib,secrets; p=pathlib.Path(".ark-private/searxng/settings.yml"); p.exists() or p.write_text("use_default_settings: true\nserver:\n  secret_key: \""+secrets.token_hex(32)+"\"\n  limiter: false\nsearch:\n  formats:\n    - html\n    - json\n")'
if docker container inspect ark-search >/dev/null 2>&1; then
 docker start ark-search
else
 docker run -d --name ark-search --restart=no -p 127.0.0.1:8888:8080 -v "$PWD/.ark-private/searxng:/etc/searxng" docker.io/searxng/searxng@sha256:98cd9865379b7e9140baffe5f26682a707ace5360c1f8dc4b47ae94f3790fa8
fi
