"""ARK's explicitly approved, resource-limited Python workspace.

The host is the owner's cloud development machine. The model cannot call
this executor directly. Docker's isolation is not equivalent to a VM.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import time
import uuid

ROOT = Path(__file__).resolve().parent / ".ark-private" / "sandbox"
IMAGE = "ark-sandbox-python:3.12"
MAX_SCRIPT = 64 * 1024
MAX_OUTPUT = 64 * 1024
MAX_TIMEOUT = 60


def _validate_script(path: Path, workspace: Path) -> Path:
    workspace = workspace.resolve()
    source = path if path.is_absolute() else workspace / path
    if source.is_symlink():
        raise ValueError("Symbolic links are not allowed.")
    source = source.resolve(strict=True)
    if workspace not in source.parents or source.suffix.lower() != ".py":
        raise ValueError("Select a Python file inside the private sandbox workspace.")
    if not source.is_file() or source.stat().st_size > MAX_SCRIPT:
        raise ValueError("Script must be a regular file no larger than 64 KiB.")
    return source


def command(name: str, input_dir: Path, timeout: int) -> list[str]:
    if not 1 <= timeout <= MAX_TIMEOUT:
        raise ValueError("Timeout must be between 1 and 60 seconds.")
    if "," in str(input_dir):
        raise ValueError("Unsupported workspace path.")
    return [
        "docker", "run", "--rm", "--name", name, "--pull=never",
        "--network=none", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--read-only", "--pids-limit=64", "--memory=256m", "--memory-swap=256m",
        "--cpus=1", "--user=65534:65534", "--init", "--ipc=none",
        "--ulimit", "nofile=128:128", "--log-driver=none",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=32m",
        "--mount", f"type=bind,source={input_dir},target=/work,readonly",
        "--workdir=/work", "--env", "PYTHONNOUSERSITE=1",
        "--env", "PYTHONDONTWRITEBYTECODE=1", IMAGE,
        "python", "-I", "-B", "/work/task.py"
    ]


def run(script: Path, approved: bool = False, timeout: int = 20, root: Path = ROOT) -> dict:
    if not approved:
        raise PermissionError("Review the exact script before using --approve.")
    workspace = root / "workspace"
    workspace.mkdir(parents=True, exist_ok=True, mode=0o700)
    source = _validate_script(script, workspace)
    if not shutil.which("docker"):
        raise RuntimeError("Docker is not available on this cloud machine.")
    # Only the approved file is copied. No inherited environment or host
    # files are mounted into the container. The path is unique for each run.
    run_id = uuid.uuid4().hex
    name = "ark-sandbox-" + run_id
    run_dir = root / "runs" / run_id
    run_dir.mkdir(parents=True, mode=0o700)
    input_dir = run_dir / "input"
    input_dir.mkdir(mode=0o755)
    target = input_dir / "task.py"
    target.write_bytes(source.read_bytes())
    target.chmod(0o444)
    cmd = command(name, input_dir, timeout)
    start = time.monotonic()
    output = bytearray()
    truncated = timed_out = False
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, bufsize=0)
        if proc.stdout is None:
            raise RuntimeError("Cannot capture sandbox output.")
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = timeout - (time.monotonic() - start)
                if remaining <= 0:
                    timed_out = True
                    break
                events = selector.select(timeout=min(remaining, 0.2))
                for key, _ in events:
                    chunk = os.read(key.fileobj.fileno(), 8192)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        break
                    room = MAX_OUTPUT - len(output)
                    output += chunk[:room]
                    if len(chunk) > room:
                        truncated = True
                        break
                if truncated or not selector.get_map():
                    break
            if timed_out or truncated:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=5)
                proc.kill()
            try:
                rc = proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=5)
                proc.kill()
                rc = proc.wait(timeout=2)
        result = {
            "returncode": rc, "timed_out": timed_out, "output_truncated": truncated,
            "elapsed_seconds": round(time.monotonic() - start, 2),
            "output": output.decode("utf-8", errors="replace"),
            "isolation": "docker; no network; read-only approved script; limited CPU, memory, PIDs"
        }
        (run_dir / "result.json").write_text(json.dumps(result, indent=2))
        return result
    finally:
        if proc is not None and proc.poll() is None:
            try:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=5)
            finally:
                proc.kill()
                proc.wait()
        # Only retain run metadata/output; do not retain copies of user code.
        target.unlink(missing_ok=True)
        input_dir.rmdir()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("script", nargs="?", type=Path)
    p.add_argument("--approve", action="store_true")
    p.add_argument("--timeout", type=int, default=20)
    p.add_argument("--workspace", action="store_true", help="Print private script workspace")
    args = p.parse_args()
    if args.workspace:
        loc = ROOT / "workspace"
        loc.mkdir(parents=True, exist_ok=True, mode=0o700)
        print(loc)
        return
    if not args.script:
        p.error("Select a reviewed Python script, or use --workspace.")
    try:
        print(json.dumps(run(args.script, args.approve, args.timeout), indent=2))
    except (ValueError, PermissionError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        p.exit(1, f"Sandbox unavailable: {exc}\n")


if __name__ == "__main__":
    main()
