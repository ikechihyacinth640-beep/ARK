"""Cooperative resource scheduling for ARK's small, private Linux cloud workspace.

Owner-started workload leases serialize participating inference and Android builds.
No unrelated process is stopped. The lease is not a sandbox or OS resource quota.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import time

BASE = Path(__file__).resolve().parent
STATE_ROOT = BASE / ".ark-private" / "resource-scheduler"
GIB = 1024 ** 3
MODEL_EXE = BASE / "runtime" / "llama-b13810" / "llama-server"
MODEL_FILE = BASE / "models" / "Nanbeige4.3-3B-Q4_K_M.gguf"
MODEL_PORT = 8080
MAX_WAIT = 120
MAX_MODEL_SECONDS = 7200
POLICIES = {
    "inference": {"free_memory_bytes": 3 * GIB, "free_disk_bytes": 512 * 1024 ** 2,
                  "max_cpu": 2, "recommended_context_tokens": 4096,
                  "note": "Run one CPU model slot; use cooperative lease while inference is active."},
    "android_build": {"free_memory_bytes": 4 * GIB, "free_disk_bytes": 3 * GIB,
                      "max_cpu": 2, "recommended_gradle_workers": 1, "recommended_jvm_heap_mb": 1536,
                      "note": "Use a reviewed build worker, no Gradle daemon, one worker, bounded timeout."},
}


class ResourceError(RuntimeError):
    """Unavailable resource, unsupported runtime or unauthorized operation."""


def _integer(value, low, high, label):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{label} must be an integer from {low} to {high}")
    return value


def _read_public_counter(path: Path) -> str | None:
    try:
        # Only callers' fixed Linux system counters; never arbitrary files.
        return path.read_text(encoding="ascii")[:8192].strip()
    except (OSError, ValueError):
        return None


def _available_memory() -> int | None:
    info = _read_public_counter(Path("/proc/meminfo")) or ""
    host = next((int(line.split()[1]) * 1024 for line in info.splitlines()
                 if line.startswith("MemAvailable:")), None)
    # Codespaces commonly use cgroup v2. If v2 reports unlimited, use host
    # available. v1 counters are included when available.
    limits = [host] if host is not None else []
    for maximum, current in (
        ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current"),
        ("/sys/fs/cgroup/memory/memory.limit_in_bytes", "/sys/fs/cgroup/memory/memory.usage_in_bytes"),
    ):
        limit = _read_public_counter(Path(maximum))
        used = _read_public_counter(Path(current))
        if limit and used and limit.isdigit() and used.isdigit() and int(limit) < 2 ** 60:
            limits.append(max(0, int(limit) - int(used)))
    return min(limits) if limits else None


def _cpu_capacity() -> float:
    try:
        cpus = float(len(os.sched_getaffinity(0)))
    except AttributeError:
        cpus = float(os.cpu_count() or 1)
    quota = (_read_public_counter(Path("/sys/fs/cgroup/cpu.max")) or "").split()
    if len(quota) == 2 and all(x.isdigit() for x in quota) and int(quota[1]):
        cpus = min(cpus, int(quota[0]) / int(quota[1]))
    return cpus


def _model_listener() -> bool:
    # Probe only ARK's fixed local model port, without sending requests or
    # attributing ownership. An occupied port may belong to anything.
    try:
        with socket.create_connection(("127.0.0.1", MODEL_PORT), timeout=0.2):
            return True
    except ConnectionRefusedError:
        return False
    except OSError as exc:
        raise ResourceError("Could not establish whether the fixed model port is free.") from exc


def _lock_directory(root: Path, create: bool) -> bool:
    root = Path(os.path.abspath(root))
    for part in reversed((root, *root.parents)):
        if part.is_symlink() or (part.exists() and not part.is_dir()):
            raise ResourceError("Unsafe scheduler state path.")
    if create:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not root.exists():
        return False
    st = root.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ResourceError("Scheduler state directory must be owned privately by this user.")
    return True


def _open_lock(root: Path, create: bool = False) -> int | None:
    if not _lock_directory(root, create):
        return None
    path = root / "workload.lock"
    mode = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    if create:
        mode |= os.O_CREAT
    try:
        fd = os.open(path, mode, 0o600)
    except FileNotFoundError:
        if not create:
            return None
        raise
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid() or st.st_mode & 0o077:
        os.close(fd)
        raise ResourceError("Invalid scheduler lock file.")
    return fd


def _lease_status(root: Path) -> dict:
    fd = _open_lock(root)
    if fd is None:
        return {"active": False, "workload": None}
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.lseek(fd, 0, os.SEEK_SET)
            raw = os.read(fd, 64).decode("ascii", errors="replace").strip()
            return {"active": True, "workload": raw if raw in POLICIES else "unknown"}
        else:
            return {"active": False, "workload": None}
    finally:
        os.close(fd)


def status(root: Path = STATE_ROOT) -> dict:
    """Read counters, fixed local listener presence and cooperative lock state."""
    return {"memory_available_bytes": _available_memory(),
            "cpu_capacity": _cpu_capacity(),
            "disk_available_bytes": shutil.disk_usage(BASE).free,
            "model_port": MODEL_PORT,
            "model_port_occupied": _model_listener(),
            "lease": _lease_status(root),
            "scheduler_type": "cooperative, no automatic service takeover"}


def _plan(workload: str, resource: dict, *, ignore_lease: bool = False) -> dict:
    if workload not in POLICIES:
        raise ValueError("Select inference or android_build.")
    policy = POLICIES[workload]
    blockers = []
    if not ignore_lease and resource["lease"]["active"]:
        blockers.append("A cooperating workload already holds the lease.")
    if resource["memory_available_bytes"] is None:
        blockers.append("Available memory could not be measured.")
    elif resource["memory_available_bytes"] < policy["free_memory_bytes"]:
        blockers.append("Insufficient available memory.")
    if resource["cpu_capacity"] < 1:
        blockers.append("Less than one effective CPU is available.")
    if resource["disk_available_bytes"] < policy["free_disk_bytes"]:
        blockers.append("Insufficient free disk for this workload.")
    if resource["model_port_occupied"]:
        blockers.append("ARK's fixed local model port is occupied; stop the model you own explicitly before starting this separate workload. No process was stopped.")
    return {"workload": workload, "ready": not blockers, "blockers": blockers,
            "policy": dict(policy), "resources": resource,
            "limitations": "Advisory preflight + cooperating lock only. No host quotas, process discovery, or guarantee of exclusive system resources."}


def plan(workload: str, root: Path = STATE_ROOT) -> dict:
    """Read-only workload proposal; does not change services or acquire lease."""
    if workload not in POLICIES:
        raise ValueError("Select inference or android_build.")
    return _plan(workload, status(root))


@contextmanager
def workload_lease(workload: str, *, approved: bool = False,
                   timeout_seconds: int = 10, root: Path = STATE_ROOT):
    """Acquire an exclusive lease for an owner-reviewed, independently bounded worker.

    timeout_seconds limits only lock acquisition. Worker code must enforce its
    own runtime/CPU/memory bounds and cleanup while still holding this lease.
    """
    if approved is not True:
        raise PermissionError("Owner must explicitly approve this workload.")
    if workload not in POLICIES:
        raise ValueError("Select inference or android_build.")
    _integer(timeout_seconds, 0, MAX_WAIT, "lease wait seconds")
    fd = _open_lock(root, create=True)
    assert fd is not None
    deadline = time.monotonic() + timeout_seconds
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise ResourceError("Timed out waiting for the cooperative workload lease.")
                time.sleep(min(0.1, left))
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, workload.encode("ascii"))
        preflight = _plan(workload, status(root), ignore_lease=True)
        if not preflight["ready"]:
            raise ResourceError(" ".join(preflight["blockers"]))
        yield preflight
    finally:
        os.close(fd)


def _trusted_file(path: Path) -> None:
    if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file():
        raise ResourceError("The fixed ARK model/runtime file is missing or uses a symbolic link. Run reviewed bootstrap separately.")


def run_model(*, approved: bool = False, seconds: int = 1800,
              context_tokens: int = 4096, root: Path = STATE_ROOT) -> dict:
    """Explicit owner-started fixed ARK inference process, foreground and bounded.

    Only the Popen child created in this call is stopped at timeout/interrupt.
    Existing listeners are blockers; no PID discovery, process-group kill or
    termination by service name. No inherited credentials or arbitrary command.
    """
    if approved is not True:
        raise PermissionError("Review the fixed model launch and approve it first.")
    _integer(seconds, 1, MAX_MODEL_SECONDS, "model lifetime seconds")
    if context_tokens not in (2048, 4096, 8192):
        raise ValueError("Choose model context 2048, 4096 or 8192 tokens.")
    with workload_lease("inference", approved=True, root=root):
        _trusted_file(MODEL_EXE)
        _trusted_file(MODEL_FILE)
        command = [str(MODEL_EXE), "-m", str(MODEL_FILE), "--host", "127.0.0.1",
                   "--port", str(MODEL_PORT), "-t", "2", "-tb", "2",
                   "-c", str(context_tokens), "-np", "1", "-ngl", "0", "--jinja"]
        proc = subprocess.Popen(command, cwd=BASE, stdin=subprocess.DEVNULL,
                                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"},
                                close_fds=True, shell=False)
        timed_out = False
        try:
            proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=8)
        return {"started": True, "returncode": proc.returncode, "timed_out": timed_out,
                "listener": "127.0.0.1:8080", "note": "Managed foreground model process exited; lease released."}



def _health_ready(timeout: float) -> bool:
    """Bounded direct loopback health request: no proxies, redirects or credentials."""
    conn = http.client.HTTPConnection("127.0.0.1", MODEL_PORT, timeout=timeout)
    try:
        conn.request("GET", "/health", headers={"Accept": "application/json", "Connection": "close"})
        response = conn.getresponse()
        if response.status != 200:
            return False
        raw = response.read(4097)
        if len(raw) > 4096:
            return False
        payload = json.loads(raw)
        return isinstance(payload, dict) and payload.get("status") == "ok"
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        conn.close()


@contextmanager
def managed_model_session(*, approved: bool = False, context_tokens: int = 4096,
                          startup_timeout: int = 300, root: Path = STATE_ROOT):
    """Start the fixed trusted ARK model, wait until ready, then hold its lease.

    The caller must bound its inference calls and use only the returned loopback
    URL. On normal exit, error or interrupt, stop only this invocation's child.
    Never terminate a pre-existing service; busy port or lease is a blocker.
    """
    if approved is not True:
        raise PermissionError("Review and approve the managed model session first.")
    _integer(startup_timeout, 1, 300, "model startup timeout seconds")
    if type(context_tokens) is not int or context_tokens not in (2048, 4096, 8192):
        raise ValueError("Choose model context 2048, 4096 or 8192 tokens.")
    with workload_lease("inference", approved=True, root=root):
        _trusted_file(MODEL_EXE)
        _trusted_file(MODEL_FILE)
        command = [str(MODEL_EXE), "-m", str(MODEL_FILE), "--host", "127.0.0.1",
                   "--port", str(MODEL_PORT), "-t", "2", "-tb", "2",
                   "-c", str(context_tokens), "-np", "1", "-ngl", "0", "--jinja"]
        # Do not emit prompt/server logs or inherit user credentials.
        proc = subprocess.Popen(command, cwd=BASE, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"},
                                close_fds=True, shell=False)
        try:
            deadline = time.monotonic() + startup_timeout
            while True:
                if proc.poll() is not None:
                    raise ResourceError("Managed ARK model exited before readiness.")
                left = deadline - time.monotonic()
                if left <= 0:
                    raise ResourceError("Managed ARK model startup timed out.")
                if _health_ready(timeout=min(1.0, left)) and proc.poll() is None:
                    break
                time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))
            yield {"base_url": f"http://127.0.0.1:{MODEL_PORT}", "context_tokens": context_tokens,
                   "ready": True, "managed_child_only": True}
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=8)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    proposal = sub.add_parser("plan")
    proposal.add_argument("workload", choices=POLICIES)
    launch = sub.add_parser("run-model")
    launch.add_argument("--approve", action="store_true", required=True)
    launch.add_argument("--seconds", type=int, default=1800)
    launch.add_argument("--context-tokens", type=int, choices=(2048, 4096, 8192), default=4096)
    args = parser.parse_args()
    try:
        result = (status() if args.command == "status" else plan(args.workload) if args.command == "plan"
                  else run_model(approved=args.approve, seconds=args.seconds, context_tokens=args.context_tokens))
        print(json.dumps(result, indent=2))
    except (ResourceError, OSError, ValueError, PermissionError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Scheduler unavailable: {exc}\n")


if __name__ == "__main__":
    main()
