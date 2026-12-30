#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
  sudo apt-get update && sudo apt-get install -y ffmpeg
fi
# Install CPU PyTorch only when missing, never GPU wheels.
if ! .venv/bin/python -c 'import torch; assert not torch.cuda.is_available()'; then
  .venv/bin/pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu 'torch==2.16.0+cpu'
fi
.venv/bin/pip install --no-cache-dir -r requirements-video.txt
.venv/bin/pip check
mkdir -p models/video/tiny models/video/resnet18
base='https://huggingface.co/Systran/faster-whisper-tiny/resolve/d90ca5fe260221311c53c58e660288d3deb8d356'
for f in config.json model.bin tokenizer.json vocabulary.txt; do
  if [ ! -s "models/video/tiny/$f" ]; then
    curl -fL --retry 2 --max-time 180 "$base/$f" -o "models/video/tiny/$f.part"
    mv "models/video/tiny/$f.part" "models/video/tiny/$f"
  fi
done
base='https://huggingface.co/microsoft/resnet-18/resolve/65a5785d9156231087c481e0c7dd33a5ff6f7e3e'
for f in config.json model.safetensors preprocessor_config.json; do
  if [ ! -s "models/video/resnet18/$f" ]; then
    curl -fL --retry 2 --max-time 180 "$base/$f" -o "models/video/resnet18/$f.part"
    mv "models/video/resnet18/$f.part" "models/video/resnet18/$f"
  fi
done
printf '%s  %s\n' 'dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1' models/video/tiny/model.bin | sha256sum -c -
printf '%s  %s\n' '1cf00ee468998c23d084361b02cffadabacb5074105564c596b8079f77ecb126' models/video/resnet18/model.safetensors | sha256sum -c -
