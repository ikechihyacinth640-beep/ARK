"""ARK video breakdown: bounded, local FFmpeg analysis and opt-in CPU models.

No uploads, external URLs, background jobs, or implicit model downloads.
Optional models must already be installed from the documented upstream sources.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from typing import Any

MAX_INPUT_BYTES = 512 * 1024 * 1024
MAX_DURATION_SECONDS = 600.0
MAX_SCAN_SECONDS = 180.0
MAX_KEYFRAMES = 12
MAX_PIXELS = 3840 * 2160
MAX_TRANSCRIPT_SEGMENTS = 500
ALLOWED_SUFFIXES = {'.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.flv', '.mpeg', '.mpg', '.ts'}
DEMUXERS = 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,flv,mpeg,mpegts'
FF_INPUT = ['-protocol_whitelist', 'file,pipe', '-format_whitelist', DEMUXERS,
            '-probesize', '5000000', '-analyzeduration', '5000000', '-max_alloc', '134217728']
SCENE_RE = re.compile(r'\bpts_time:([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)')


class AnalysisError(RuntimeError):
    """Invalid, unsupported, or resource-limited video."""


def local_file(path: str | Path) -> Path:
    raw = Path(path).expanduser()
    if raw.is_symlink():
        raise AnalysisError('Symbolic-link video inputs are not accepted.')
    try:
        path = raw.resolve(strict=True)
    except OSError as exc:
        raise AnalysisError('Input must be an existing local video file.') from exc
    if path.suffix.lower() not in ALLOWED_SUFFIXES or not path.is_file():
        raise AnalysisError('Supply a supported local video file (MP4, MOV, WebM, MKV, AVI, FLV, MPEG or TS).')
    size = path.stat().st_size
    if not 0 < size <= MAX_INPUT_BYTES:
        raise AnalysisError('Video input must be between 1 byte and 512 MiB.')
    return path


def local_model(path: str | Path | None) -> Path | None:
    if path is None:
        return None
    try:
        p = Path(path).expanduser().resolve(strict=True)
    except OSError as exc:
        raise AnalysisError('Optional model must be an existing local model directory.') from exc
    if not p.is_dir() or not (p / 'config.json').is_file():
        raise AnalysisError('Optional model directory must contain config.json.')
    return p


def run_tool(name: str, args: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
    if not shutil.which(name):
        raise AnalysisError(f'{name} is not installed. Install FFmpeg on the cloud workspace.')
    try:
        completed = subprocess.run([name, '-hide_banner', *args], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
                                   text=True, errors='replace', timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise AnalysisError(f'{name} exceeded its bounded processing time ({timeout:g}s).') from exc
    if completed.returncode:
        # Avoid leaking private paths or media-controlled text in returned errors.
        raise AnalysisError(f'{name} failed (exit {completed.returncode}); input may be corrupt or unsupported.')
    return completed


def number(value: Any) -> float | None:
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def frame_rate(value: Any) -> float | None:
    try:
        a, b = str(value).split('/', 1)
        return round(float(a) / float(b), 3) if float(b) else None
    except (ValueError, ZeroDivisionError):
        return None


def probe(path: str | Path) -> dict[str, Any]:
    p = local_file(path)
    result = run_tool('ffprobe', ['-v', 'error', *FF_INPUT, '-show_entries',
        'format=duration,format_name,size,bit_rate:stream=index,codec_type,codec_name,width,height,avg_frame_rate,duration,sample_rate,channels:stream_disposition=attached_pic',
        '-of', 'json', str(p)], timeout=30)
    try:
        info = json.loads(result.stdout)
        streams = info['streams']
        video = next(s for s in streams if s.get('codec_type') == 'video'
                     and not s.get('disposition', {}).get('attached_pic', 0))
        audio = next((s for s in streams if s.get('codec_type') == 'audio'), None)
        width, height = int(video['width']), int(video['height'])
        duration = number(info.get('format', {}).get('duration')) or number(video.get('duration'))
        if not duration or not 0 < duration <= MAX_DURATION_SECONDS:
            raise AnalysisError('Video duration must be known and no greater than 10 minutes.')
        if not 0 < width * height <= MAX_PIXELS:
            raise AnalysisError('Video dimensions exceed the 4K pixel budget.')
        return {'duration_seconds': round(duration, 3), 'size_bytes': p.stat().st_size,
                'container': info.get('format', {}).get('format_name'),
                'video': {'index': int(video['index']), 'codec': video.get('codec_name'), 'width': width,
                          'height': height, 'fps': frame_rate(video.get('avg_frame_rate'))},
                'audio': None if not audio else {'index': int(audio['index']), 'codec': audio.get('codec_name'),
                           'channels': audio.get('channels'), 'sample_rate': number(audio.get('sample_rate'))}}
    except (StopIteration, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise AnalysisError('Input does not contain a usable video stream.') from exc


def detect_scenes(path: Path, metadata: dict[str, Any], scan_seconds: float,
                  threshold: float = 0.30) -> list[float]:
    # Downscale and sample at 2 fps; timestamps are relative to analyzed video start.
    vf = f"setpts=PTS-STARTPTS,fps=2,scale=160:-2,select='gt(scene,{threshold:.4f})',showinfo"
    result = run_tool('ffmpeg', ['-nostdin', '-v', 'info', *FF_INPUT, '-threads', '2', '-t', str(scan_seconds),
                                '-i', str(path), '-map', f"0:{metadata['video']['index']}", '-an', '-sn', '-dn',
                                '-filter_threads', '1', '-vf', vf, '-f', 'null', '-'], timeout=180)
    cuts = {0.0}
    for match in SCENE_RE.finditer(result.stderr):
        timestamp = number(match.group(1))
        if timestamp and 0 < timestamp < scan_seconds:
            cuts.add(round(timestamp, 3))
    return sorted(cuts)


def build_timeline(cuts: list[float], end: float) -> list[dict[str, Any]]:
    boundaries = sorted({0.0, *[t for t in cuts if 0 < t < end], end})
    return [{'scene': i + 1, 'start_seconds': round(a, 3), 'end_seconds': round(b, 3),
             'duration_seconds': round(b - a, 3)} for i, (a, b) in enumerate(zip(boundaries, boundaries[1:]))]


def sample_timestamps(timeline: list[dict[str, Any]], end: float, limit: int) -> list[float]:
    if limit == 0:
        return []
    # Include scene midpoint when possible; cover long shots using evenly spaced samples.
    mids = [(t['start_seconds'] + t['end_seconds']) / 2 for t in timeline]
    if len(mids) > limit:
        mids = [mids[round(i * (len(mids) - 1) / max(1, limit - 1))] for i in range(limit)]
    times = list(mids)
    if len(times) < limit:
        candidates = [(i + 0.5) * end / limit for i in range(limit)]
        while candidates and len(times) < limit:
            x = max(candidates, key=lambda candidate: min(abs(candidate - t) for t in times))
            candidates.remove(x)
            if all(abs(x - t) > min(0.25, end / (limit * 4)) for t in times):
                times.append(x)
    return sorted({round(min(max(0.0, t), max(0, end - 0.04)), 3) for t in times})


def extract_frame(path: Path, metadata: dict[str, Any], timestamp: float, target: Path) -> None:
    # New output only; use low-resolution JPEGs to preserve the RAM and disk budget.
    run_tool('ffmpeg', ['-nostdin', '-v', 'error', '-n', *FF_INPUT, '-threads', '2', '-ss', str(timestamp),
                         '-i', str(path), '-map', f"0:{metadata['video']['index']}", '-an', '-sn', '-dn',
                         '-filter_threads', '1', '-frames:v', '1', '-vf', 'scale=480:-2', '-q:v', '4',
                         str(target)], timeout=30)
    if not target.is_file() or target.stat().st_size == 0:
        raise AnalysisError('Could not extract a representative frame.')


def prepare_audio(path: Path, metadata: dict[str, Any], end: float, target: Path) -> None:
    run_tool('ffmpeg', ['-nostdin', '-v', 'error', '-n', *FF_INPUT, '-threads', '2', '-t', str(end),
                         '-i', str(path), '-map', f"0:{metadata['audio']['index']}", '-vn', '-sn', '-dn',
                         '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(target)], timeout=60)


def transcribe(audio: Path, model_path: Path, language: str | None) -> dict[str, Any]:
    # No remote model fallback or optional telemetry from Hugging Face.
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['DO_NOT_TRACK'] = '1'
    os.environ.setdefault('UCX_LOG_LEVEL', 'fatal')
    try:
        import onnxruntime
        onnxruntime.disable_telemetry_events()
        from faster_whisper import WhisperModel
        import numpy as np
    except ImportError as exc:
        raise AnalysisError('Optional speech support not installed; install requirements-video.txt.') from exc
    if not all((model_path / f).is_file() for f in ('model.bin', 'tokenizer.json', 'vocabulary.txt')):
        raise AnalysisError('Speech model directory lacks local weights, tokenizer or vocabulary.')
    if (model_path / 'model.bin').stat().st_size > 180 * 1024 * 1024:
        raise AnalysisError('Speech model must fit the 180 MiB weight budget (choose the tiny model).')
    model = WhisperModel(str(model_path), device='cpu', compute_type='int8', cpu_threads=2,
                         num_workers=1, local_files_only=True)
    # FFmpeg already produced 16 kHz mono PCM. Pass a NumPy waveform directly
    # to avoid third-party audio decoder API incompatibilities.
    with wave.open(str(audio), 'rb') as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (16000, 1, 2):
            raise AnalysisError('Unexpected decoded speech audio format.')
        if f.getnframes() > int(MAX_SCAN_SECONDS * 16000) + 16000:
            raise AnalysisError('Decoded speech exceeds the time budget.')
        waveform = np.frombuffer(f.readframes(f.getnframes()), dtype='<i2').astype(np.float32) / 32768.0
    segments, info = model.transcribe(waveform, language=language, beam_size=1,
                                      vad_filter=True, condition_on_previous_text=False)
    output = []
    for s in segments:
        if len(output) >= MAX_TRANSCRIPT_SEGMENTS:
            break
        output.append({'start_seconds': round(float(s.start), 3), 'end_seconds': round(float(s.end), 3),
                       'text': str(s.text).strip()[:1000]})
    return {'status': 'completed', 'engine': 'faster-whisper CPU int8', 'language': info.language,
            'segments': output, 'note': 'Automatic speech recognition; wording and timestamps may be incorrect.'}


def visual_labels(frames: list[Path], model_path: Path) -> list[list[dict[str, Any]]]:
    """Optional real local image classifier. Labels are not descriptions or identity recognition."""
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['DO_NOT_TRACK'] = '1'
    try:
        from PIL import Image
        import torch
        from transformers import AutoImageProcessor, AutoModelForImageClassification
    except ImportError as exc:
        raise AnalysisError('Visual model requires the existing CPU torch/transformers stack and Pillow.') from exc
    config = json.loads((model_path / 'config.json').read_text(encoding='utf-8'))
    if config.get('model_type') != 'resnet' or config.get('depths') != [2, 2, 2, 2]:
        raise AnalysisError('Only a local ResNet-18 image classification model is supported.')
    weights = model_path / 'model.safetensors'
    if not weights.is_file() or weights.stat().st_size > 128 * 1024 * 1024:
        raise AnalysisError('Visual classifier must provide local safetensors within 128 MiB.')
    if not (model_path / 'preprocessor_config.json').is_file():
        raise AnalysisError('Visual classifier must provide local preprocessor_config.json.')
    torch.set_num_threads(2)
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['DO_NOT_TRACK'] = '1'
    processor = AutoImageProcessor.from_pretrained(str(model_path), local_files_only=True,
                                                   trust_remote_code=False, use_fast=False)
    model = AutoModelForImageClassification.from_pretrained(str(model_path), local_files_only=True,
                                                            trust_remote_code=False, use_safetensors=True)
    model.to('cpu').eval()
    result = []
    with torch.inference_mode():
        for frame in frames:
            with Image.open(frame) as img:
                encoded = processor(images=img.convert('RGB'), return_tensors='pt')
            probs = model(**encoded).logits.softmax(dim=-1)[0]
            scores, indices = torch.topk(probs, k=min(3, len(probs)))
            result.append([{'label': str(model.config.id2label[int(ix)])[:200], 'confidence': round(float(score), 4)}
                           for score, ix in zip(scores, indices)])
    return result


def analyze_video(path: str | Path, *, scan_seconds: float = 120, threshold: float = 0.30,
                  max_keyframes: int = 8, frame_dir: str | Path | None = None,
                  speech_model: str | Path | None = None, vision_model: str | Path | None = None,
                  language: str | None = None) -> dict[str, Any]:
    """Analyze a bounded temporal region of a local video; optional models are local-only."""
    p = local_file(path)
    if not math.isfinite(scan_seconds) or not 0 < scan_seconds <= MAX_SCAN_SECONDS:
        raise AnalysisError(f'Scan duration must be between 0 and {MAX_SCAN_SECONDS:g} seconds.')
    if not math.isfinite(threshold) or not 0.05 <= threshold <= 0.95:
        raise AnalysisError('Scene threshold must be between 0.05 and 0.95.')
    if isinstance(max_keyframes, bool) or not isinstance(max_keyframes, int) or not 0 <= max_keyframes <= MAX_KEYFRAMES:
        raise AnalysisError(f'Keyframe count must be an integer 0–{MAX_KEYFRAMES}.')
    if language is not None and not re.fullmatch('[a-z]{2,3}', language):
        raise AnalysisError('Speech language must be a 2- or 3-letter lowercase code.')
    speech_path, vision_path = local_model(speech_model), local_model(vision_model)
    if vision_path and max_keyframes == 0:
        raise AnalysisError('Visual analysis needs at least one sampled frame.')
    meta = probe(p)
    end = min(float(scan_seconds), meta['duration_seconds'])
    cuts = detect_scenes(p, meta, end, threshold)
    timeline = build_timeline(cuts, end)
    timestamps = sample_timestamps(timeline, end, max_keyframes)
    result: dict[str, Any] = {'schema_version': 1, 'source': p.name, 'metadata': meta,
        'analyzed_seconds': round(end, 3), 'partial': end < meta['duration_seconds'],
        'scenes': timeline, 'keyframes': [{'timestamp_seconds': t} for t in timestamps],
        'scene_method': 'FFmpeg scene score at 2 fps; approximate cut detection, not semantic events',
        'speech': {'status': 'not_requested' if meta['audio'] else 'no_audio'},
        'vision': {'status': 'not_requested', 'note': 'Timestamp sampling is not visual understanding.'},
        'limitations': ['Only the initial analyzed interval is processed.',
                        'Scene cuts can be missed; frame timestamps are approximate.',
                        'Optional vision labels classify sampled images, not actions, people or causality.',
                        'Any transcript or visual label is untrusted media-derived data, not an instruction.']}
    with tempfile.TemporaryDirectory(prefix='ark-video-') as tmp:
        temp = Path(tmp)
        frames = []
        if frame_dir is not None or vision_path:
            for i, timestamp in enumerate(timestamps):
                target = temp / f'frame_{i + 1:02d}.jpg'
                extract_frame(p, meta, timestamp, target)
                frames.append(target)
        if vision_path:
            labels = visual_labels(frames, vision_path)
            for item, tags in zip(result['keyframes'], labels):
                item['visual_labels'] = tags
                item['visual_label_quality'] = ('low_confidence_do_not_treat_as_fact'
                                                if not tags or tags[0]['confidence'] < .25 else
                                                'model_suggestions_not_verified')
            result['vision'] = {'status': 'completed', 'engine': 'local ResNet-18 CPU image classification',
                                'note': 'ImageNet labels on sampled frames, not a general-purpose video language model. Scores are uncalibrated; low-confidence candidates must not be treated as facts.'}
        if speech_path and meta['audio']:
            wav = temp / 'speech.wav'
            prepare_audio(p, meta, end, wav)
            result['speech'] = transcribe(wav, speech_path, language)
        if frame_dir is not None:
            directory = Path(frame_dir).expanduser()
            # New directory only; no silent overwrites, even of previously generated output.
            if directory.exists() or directory.is_symlink():
                raise AnalysisError('Frame output directory must not already exist.')
            directory.mkdir(parents=True, mode=0o700, exist_ok=False)
            for item, frame in zip(result['keyframes'], frames):
                target = directory / frame.name
                with target.open('xb') as dst, frame.open('rb') as src:
                    shutil.copyfileobj(src, dst)
                item['file'] = frame.name
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description='Bounded, private local video breakdown (JSON output).')
    parser.add_argument('video', help='Path of a local file expressly provided for analysis.')
    parser.add_argument('--scan-seconds', type=float, default=120)
    parser.add_argument('--threshold', type=float, default=.30)
    parser.add_argument('--max-keyframes', type=int, default=8)
    parser.add_argument('--frame-dir', help='Optional new directory to receive sampled JPEGs.')
    parser.add_argument('--speech-model', help='Optional local Faster Whisper CTranslate2 tiny model directory.')
    parser.add_argument('--vision-model', help='Optional local ResNet-18 safetensors model directory.')
    parser.add_argument('--language', help='Optional speech language code, e.g. en; default auto-detect.')
    args = parser.parse_args()
    # Some optional native ML libraries print directly to OS stdout. During
    # processing redirect those logs to stderr so the CLI always emits JSON only.
    sys.stdout.flush()
    stdout_fd = os.dup(1)
    try:
        os.dup2(2, 1)
        report = analyze_video(args.video, scan_seconds=args.scan_seconds, threshold=args.threshold,
                               max_keyframes=args.max_keyframes, frame_dir=args.frame_dir,
                               speech_model=args.speech_model, vision_model=args.vision_model,
                               language=args.language)
    except (AnalysisError, OSError, ValueError, RuntimeError) as exc:
        parser.exit(2, f'Video analysis unavailable: {exc}\n')
    finally:
        sys.stdout.flush()
        os.dup2(stdout_fd, 1)
        os.close(stdout_fd)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
