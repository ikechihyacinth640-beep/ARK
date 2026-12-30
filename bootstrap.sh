#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p models runtime .ark-private
m=Nanbeige4.3-3B-Q4_K_M.gguf
if [ ! -f "models/$m" ]; then
 curl -fL --retry 2 --max-time 1200 "https://huggingface.co/Nanbeige/Nanbeige4.3-3B-GGUF/resolve/main/$m" -o "models/$m.part"
 echo "13e6af49c47760a4f05cb438ca6d0828ff351f937e9f3fd78ae87a54b23c67d8  models/$m.part" | sha256sum -c -
 mv "models/$m.part" "models/$m"
fi
echo "13e6af49c47760a4f05cb438ca6d0828ff351f937e9f3fd78ae87a54b23c67d8  models/$m" | sha256sum -c -
if [ ! -x runtime/llama-b13810/llama-server ]; then
 curl -fL --retry 2 --max-time 180 'https://github.com/ggml-org/llama.cpp/releases/download/b13810/llama-b13810-bin-ubuntu-x64.tar.gz' -o runtime/llama.tar.gz
 echo 'b706b790b13ab9320bcfe9e1c6ea9c7d0bd67b9f29d6859cb7fa708b3fa6438d  runtime/llama.tar.gz' | sha256sum -c -
 tar -xzf runtime/llama.tar.gz -C runtime
fi
