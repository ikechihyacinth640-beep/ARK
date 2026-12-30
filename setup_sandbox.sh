#!/usr/bin/env bash
set -euo pipefail
# Official upstream image; pin the local tag to its downloaded immutable ID.
docker pull python:3.12-slim
docker tag "$(docker image inspect --format '{{.Id}}' python:3.12-slim)" ark-sandbox-python:3.12
docker image inspect --format 'Sandbox image ID: {{.Id}}' ark-sandbox-python:3.12
