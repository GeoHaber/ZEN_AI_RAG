"""Which processes ZEN_AI_RAG may stop: only the ones it started and recorded.

A PID is ours only if the owned-PID registry (written when we spawn a child)
lists it AND its create_time (and name, when recorded) still match. Holding one
of our ports or having our exe name never qualifies: MARKET_AI listens on :8001,
the shared llama-server in C:\\Ai\\_bin serves zen_core_libs, IDEs hold sockets.
No config import, so root utils.py and src/utils.py share this one predicate.
"""

import contextlib
import json
import os
import threading
import time
from pathlib import Path

try:
    import psutil
except ImportError:
    psutil = None

REGISTRY_NAME = ".zenai_owned_pids.json"
CREATE_TIME_TOLERANCE_S = 2.0


def load_registry(path) -> dict:
    """Called dynamically: by name, through a table, or by a framework."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def protected_pids() -> set:
    """This process and its ancestors (shell, pytest, IDE) are never targets."""
    pids = {os.getpid()}
    if psutil:
        try:
            pids.update(p.pid for p in psutil.Process(os.getpid()).parents())
        except (psutil.Error, OSError):
            pass
    return pids


def is_owned(pid, entries: dict) -> bool:
    """Used by: owned_pids, utils.ProcessManager.prune_owned."""
    if not psutil or not pid:
        return False
    info = entries.get(str(pid))
    if not isinstance(info, dict) or info.get("create_time") is None:
        return False  # cheap miss first: callers scan every process on the machine
    if pid in protected_pids():
        return False
    try:
        proc = psutil.Process(pid)
        if abs(proc.create_time() - float(info["create_time"])) > CREATE_TIME_TOLERANCE_S:
            return False  # PID reused by another process
        name = (info.get("name") or "").lower()
        if name and name != proc.name().lower():
            return False
    except (psutil.Error, OSError, TypeError, ValueError):
        return False
    return True


def owned_pids(entries: dict) -> set:
    """Validated registry PIDs plus their live descendants.

    Descendants count because a venv python.exe on Windows is a launcher: the PID
    Popen returns is not the interpreter that holds the socket. Compute once per scan.
    """
    if not psutil or not entries:
        return set()
    roots = {int(k) for k in entries if str(k).isdigit() and is_owned(int(k), entries)}
    ours = set(roots)
    # One level at a time: a child must be no older than its parent, or its ppid
    # points at a recycled PID and it is someone else's process.
    stack = []
    for pid in roots:
        try:
            stack.append(psutil.Process(pid))
        except (psutil.Error, OSError):
            pass
    while stack:
        parent = stack.pop()
        try:
            parent_ct = parent.create_time()
            children = parent.children(recursive=False)
        except (psutil.Error, OSError):
            continue
        for child in children:
            try:
                if child.pid in ours or child.create_time() < parent_ct:
                    continue
            except (psutil.Error, OSError):
                continue
            ours.add(child.pid)
            stack.append(child)
    return ours - protected_pids() if ours else ours


def ours_to_kill(entries: dict) -> set:
    """PIDs this process may stop: owned_pids(entries) plus our own live children (no older than us)."""
    ours = owned_pids(entries)
    if not psutil:
        return ours
    try:
        me = psutil.Process(os.getpid())
        my_ct = me.create_time()
        children = me.children(recursive=True)
    except (psutil.Error, OSError):
        return ours
    for child in children:
        try:
            if child.create_time() >= my_ct:
                ours.add(child.pid)
        except (psutil.Error, OSError):
            continue  # exited between listing and checking: just skip it
    return ours


_lock_depth = threading.local()


@contextlib.contextmanager
def registry_lock(registry_path, timeout: float = 10.0):
    """Exclusive lock across processes (server, experts, UI) for a registry load-modify-save.

    Re-entrant within a thread. Raises TimeoutError rather than writing unlocked.
    """
    depth = getattr(_lock_depth, "n", 0)
    if depth:
        _lock_depth.n = depth + 1
        try:
            yield
        finally:
            _lock_depth.n = depth
        return
    lock_file = Path(f"{registry_path}.lock")
    with open(lock_file, "a+b") as fh:
        deadline = time.monotonic() + timeout
        while True:
            try:
                _lock(fh)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"registry lock busy: {lock_file}")
                time.sleep(0.02)
        _lock_depth.n = 1
        try:
            yield
        finally:
            _lock_depth.n = 0
            _unlock(fh)


if os.name == "nt":
    import msvcrt

    def _lock(fh):
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(fh):
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(fh):
        """Used by: registry_lock."""
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fh):
        """Used by: registry_lock."""
        fcntl.flock(fh, fcntl.LOCK_UN)


def describe(pid) -> str:
    """Used by: utils.ProcessManager.get_zombies, utils.kill_process_by_port."""
    try:
        return f"{psutil.Process(pid).name()} (PID {pid})"
    except Exception:
        return f"PID {pid}"
