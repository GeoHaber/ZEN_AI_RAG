# -*- coding: utf-8 -*-
"""
utils.py - ZenAI Unified Utility System
=======================================
Consolidated utilities for process management, hardware profiling, and diagnostics.
Strictly follows zena_master_spec.md v3.1.
"""

import os
import sys
import json
import time
import contextlib
import threading
import socket
import logging
import subprocess
import signal
import hashlib
from pathlib import Path
from typing import List, Dict

try:
    import psutil
except ImportError:
    psutil = None

from config_system import EMOJI, config
import process_ownership

# --- Global Logic ---
BASE_DIR = config.BASE_DIR

# --- Logging Setup ---
proc_name = str(getattr(sys.modules.get("__main__"), "__file__", "unknown"))
if "start_llm.py" in proc_name:
    CURRENT_LOG_FILE = BASE_DIR / "zenai_engine.log"
    LOG_NAME = "ZenAIEngine"  # Keep LOG_NAME for getLogger
elif "zena.py" in proc_name:
    CURRENT_LOG_FILE = BASE_DIR / "zenai_ui.log"
    LOG_NAME = "ZenAIUI"  # Keep LOG_NAME for getLogger
else:
    CURRENT_LOG_FILE = BASE_DIR / "zenai_shared.log"
    LOG_NAME = "ZenAIShared"  # Keep LOG_NAME for getLogger

logger = logging.getLogger(LOG_NAME)


def next_free_backup(path) -> Path:
    """The first unused backup name for ``path``: ``x.bak``, then ``x.bak2``, ``x.bak3`` ...

    Binary updates used to delete the old ``.bak`` to make room for a new one; after a
    failed update that old backup can be the only working copy, so never reuse a name.
    """
    base = Path(str(path))
    candidate, n = base, 1
    while candidate.exists():
        n += 1
        candidate = base.with_name(f"{base.name}{n}")
    return candidate


def safe_print(*args, level: str = "info", **kwargs):
    """Thread-safe and encoding-safe print with automatic flush.

    Handles:
    - UnicodeEncodeError: strips non-ASCII chars on encoding failures
    - OSError: silently skips print when no console is attached (Windows Explorer launch)
    """
    kwargs["flush"] = kwargs.get("flush", True)
    sep = kwargs.get("sep", " ")
    text = sep.join(str(a) for a in args)

    try:
        print(text, **kwargs)
    except UnicodeEncodeError:
        # Fallback: strip non-ASCII characters
        safe_args = [str(a).encode("ascii", "ignore").decode("ascii") for a in args]
        try:
            print(sep.join(safe_args), **kwargs)
        except OSError:
            pass  # No console attached, skip output
    except OSError:
        pass

    # Aggressive Flush
    try:
        sys.stdout.flush()
    except Exception:
        pass

    try:
        sys.stdout.flush()
    except (OSError, AttributeError):
        pass  # stdout may be None or invalid

    # Forward to logger (always works, writes to file)
    lvl = level.lower()
    if lvl == "debug":
        logger.debug(text)
    elif lvl == "warning":
        logger.warning(text)
    elif lvl == "error":
        logger.error(text)
    else:
        logger.info(text)


def sha256sum(path: Path) -> str:
    """Computes SHA256 hash of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


# --- Networking ---
def is_port_active(port: int, host: str = "127.0.0.1") -> bool:
    """Checks if a TCP port is open/active."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        return s.connect_ex((host, port)) == 0


def wait_for_port(port: int, timeout: int = 60, host: str = "127.0.0.1") -> bool:
    """Waits for a port to become active."""
    start = time.time()
    while time.time() - start < timeout:
        if is_port_active(port, host):
            return True
        time.sleep(1)
    return False


# --- Process Management ---
class ProcessManager:
    """Unified handler for process lifecycle and 'Zombie' pruning."""

    @staticmethod
    def get_zombies(ports: List[int] = None, scripts: List[str] = None) -> Dict[int, Dict]:
        """Stale processes ZEN_AI_RAG started (owned-PID registry) on our ports or running our scripts.

        Anything else on those ports or with those names is reported and left alone.
        """
        zombies = {}
        if not psutil:
            return zombies
        ours = process_ownership.owned_pids(ProcessManager._load_owned_pids())
        foreign = set()

        target_ports = ports or [config.llm_port, config.mgmt_port, config.ui_port, config.voice_port]
        raw_scripts = scripts if scripts is not None else ["zena.py", "start_llm.py", "llama-server.exe"]
        # Never treat generic interpreter names as hanging-instance script targets
        _generic_interpreters = {"python", "python.exe", "pythonw", "pythonw.exe", "pwsh", "pwsh.exe"}
        target_scripts = [s for s in raw_scripts if s.lower() not in _generic_interpreters]

        # Protect current process and all ancestors (shell, pytest, IDE) from self-termination
        current_pid = os.getpid()
        protected_pids = {current_pid}
        try:
            for parent in psutil.Process(current_pid).parents():
                protected_pids.add(parent.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass

        # 1. Port-based detection
        try:
            for conn in psutil.net_connections(kind="inet"):
                if (
                    not conn.pid
                    or not conn.laddr
                    or conn.laddr.port not in target_ports
                    or conn.status != "LISTEN"
                ):
                    continue
                if conn.pid in protected_pids:
                    continue
                if conn.pid not in ours:
                    if conn.pid not in foreign:
                        foreign.add(conn.pid)
                        safe_print(
                            f"[Guard] Port {conn.laddr.port} is held by {process_ownership.describe(conn.pid)}, "
                            "which is not recorded as started by ZEN_AI_RAG; leaving it alone.",
                            level="warning",
                        )
                    continue
                try:
                    p = psutil.Process(conn.pid)
                    zombies[conn.pid] = {
                        "type": "Port Conflict",
                        "port": conn.laddr.port,
                        "name": p.name(),
                        "cmd": " ".join(p.cmdline()[:3]),
                    }
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        except (psutil.AccessDenied, OSError):
            pass  # Connection iteration failed

        # 2. Script-based detection
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                pid = p.info["pid"]
                if pid in protected_pids or pid in zombies or pid in foreign:
                    continue
                if pid not in ours:
                    continue
                cmd = p.info["cmdline"] or []
                cmd_str = " ".join(cmd).lower()
                for target in target_scripts:
                    if target.lower() not in cmd_str:
                        continue
                    zombies[pid] = {
                        "type": "Hanging Instance",
                        "port": "N/A",
                        "name": p.info["name"],
                        "cmd": cmd_str[:100],
                    }
                    break
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return zombies

    @staticmethod
    def kill_tree(pid: int):
        """Terminate a process we started (our child, or recorded in the registry) and its children."""
        try:
            if not psutil or not psutil.pid_exists(pid):
                return
            if pid not in process_ownership.ours_to_kill(ProcessManager._load_owned_pids()):
                logger.warning("[ProcessManager] kill_tree refused PID %s: not started by this process", pid)
                return
            parent = psutil.Process(pid)
            for child in parent.children(recursive=True):
                try:
                    child.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            parent.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass

    @staticmethod
    def prune(auto_confirm: bool = False, ports: List[int] = None, scripts: List[str] = None, **kwargs) -> bool:
        """Detect and kill zombies for a clean startup."""
        # Map allowed_names to scripts for backward compatibility
        if "allowed_names" in kwargs:
            scripts = kwargs["allowed_names"]

        zombies = ProcessManager.get_zombies(ports=ports, scripts=scripts)
        if not zombies:
            return True

        safe_print(f"\n{EMOJI['warning']} ZOMBIE PROCESSES DETECTED")
        for pid, info in zombies.items():
            safe_print(f"  - [{info['type']}] {info['name']} (PID: {pid}, Port: {info['port']})")

        if not auto_confirm:
            ans = input("\nKill these processes to allow a clean startup? (y/n): ").lower()
            if ans != "y":
                return False

        ours = process_ownership.owned_pids(ProcessManager._load_owned_pids())
        for pid in zombies:
            if pid not in ours:
                continue  # re-checked at kill time: never auto-kill anything we did not start
            try:
                psutil.Process(pid).kill()
                safe_print(f"  {EMOJI['success']} Terminated PID {pid}")
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                pass
        time.sleep(1)
        return True

    _OWNED_PIDS_FILE = BASE_DIR / ".zenai_owned_pids.json"
    _REGISTRY_LOCK = threading.RLock()

    @staticmethod
    @contextlib.contextmanager
    def _locked():
        """Thread lock plus a file lock shared with every ZEN_AI_RAG process (server, experts, UI)."""
        with ProcessManager._REGISTRY_LOCK, process_ownership.registry_lock(ProcessManager._OWNED_PIDS_FILE):
            yield

    @staticmethod
    def _load_owned_pids() -> Dict[str, Dict]:
        """Load the registry of child PIDs spawned by this ZEN_AI_RAG app."""
        try:
            if ProcessManager._OWNED_PIDS_FILE.exists():
                data = json.loads(ProcessManager._OWNED_PIDS_FILE.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {}

    @staticmethod
    def _save_owned_pids(entries: Dict[str, Dict]) -> None:
        """Persist the registry of child PIDs spawned by this ZEN_AI_RAG app."""
        # temp file + replace: a crash mid-write leaves the previous registry intact
        target = Path(ProcessManager._OWNED_PIDS_FILE)
        tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(entries, indent=2), encoding="utf-8")
            os.replace(tmp, target)
        except Exception:
            try:
                tmp.unlink()
            except OSError:
                pass

    @staticmethod
    def _update_registry(mutate) -> None:
        """Locked load -> mutate(entries) -> save. A busy lock skips the write (fails closed)."""
        try:
            with ProcessManager._locked():
                entries = ProcessManager._load_owned_pids()
                mutate(entries)
                ProcessManager._save_owned_pids(entries)
        except TimeoutError as exc:
            logger.warning("[ProcessManager] owned-PID registry not updated: %s", exc)

    @staticmethod
    def register_owned_pid(pid: int, name: str = "", port: int = None) -> None:
        """Record a child PID started by ZEN_AI_RAG so only our own stale processes are ever pruned."""
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            return  # e.g. a mocked Popen in tests
        create_time = None
        proc_name_actual = name
        if psutil:
            try:
                p = psutil.Process(pid)
                create_time = p.create_time()
                proc_name_actual = proc_name_actual or p.name()
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                return
        record = {"name": proc_name_actual, "port": port, "create_time": create_time}
        ProcessManager._update_registry(lambda entries: entries.__setitem__(str(pid), record))

    @staticmethod
    def unregister_owned_pid(pid: int) -> None:
        """Remove a child PID from the owned-process registry after shutdown."""
        if not pid:
            return
        ProcessManager._update_registry(lambda entries: entries.pop(str(pid), None))

    @staticmethod
    def prune_owned(ports: List[int] = None) -> List[int]:
        """Terminate ONLY stale processes previously spawned and recorded by ZEN_AI_RAG."""
        if not psutil:
            return []
        try:
            with ProcessManager._locked():
                entries = ProcessManager._load_owned_pids()
        except TimeoutError as exc:
            logger.warning("[ProcessManager] prune skipped, registry busy: %s", exc)
            return []
        if not entries:
            return []

        current_pid = os.getpid()
        protected_pids = {current_pid}
        try:
            for parent in psutil.Process(current_pid).parents():
                protected_pids.add(parent.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass

        killed: List[int] = []
        remaining: Dict[str, Dict] = {}
        for pid_str, info in entries.items():
            try:
                pid = int(pid_str)
            except ValueError:
                continue
            if pid in protected_pids:
                remaining[pid_str] = info
                continue
            if ports is not None and info.get("port") not in ports:
                # Keep tracking owned processes on other ports
                if psutil.pid_exists(pid):
                    remaining[pid_str] = info
                continue
            if not process_ownership.is_owned(pid, entries):
                continue  # dead, or PID reused by an unrelated process: drop the entry, touch nothing
            try:
                p = psutil.Process(pid)
                # its descendants are ours too (a venv python.exe launcher's real interpreter holds the
                # socket); owned_pids applies the same age check, so a recycled-PID adoptee is spared
                for child_pid in process_ownership.owned_pids({pid_str: info}) - {pid}:
                    try:
                        psutil.Process(child_pid).terminate()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                p.terminate()
                try:
                    p.wait(timeout=3)
                except psutil.TimeoutExpired:
                    p.kill()
                killed.append(pid)
                safe_print(f"  {EMOJI['success']} Terminated owned stale PID {pid} ({p.name()})")
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue

        dropped = set(entries) - set(remaining)
        if dropped:

            def _drop(latest):
                """Passed by reference from: ProcessManager.prune_owned."""
                for pid_str in dropped:
                    if latest.get(pid_str) == entries[pid_str]:
                        latest.pop(pid_str, None)

            ProcessManager._update_registry(_drop)
        return killed


# --- Hardware Profiling ---
# --- Hardware Profiling (Moved to zena_mode.resource_detect) ---
try:
    from zena_mode.resource_detect import HardwareProfiler
except ImportError:
    # Fallback to keep utils valid even if zena_mode path issues exist during dev
    class HardwareProfiler:
        """HardwareProfiler class."""

        @staticmethod
        def get_profile():
            return {"type": "CPU", "ram_gb": 8.0, "vram_mb": 0, "free_vram_mb": 0, "threads": os.cpu_count() or 4}


def ensure_package(import_name: str, install_name: str = None):
    """Guarantees a Python package is available."""
    if not install_name:
        install_name = import_name
    try:
        __import__(import_name)
    except ImportError:
        logger.info(f"[Packages] Installing {install_name}...")
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", install_name], stdout=subprocess.DEVNULL, shell=False
        )


def restart_program():
    """Restarts the current python program."""
    os.execl(sys.executable, sys.executable, *sys.argv)


class DiagnosticRunner:
    """v3.1 Smoke Test Engine."""

    @staticmethod
    async def run_smoke_test():
        """Run smoke test."""
        results = []
        safe_print(f"\n{EMOJI['search']} Running Global System Health Check...")

        # 1. Config Check
        results.append(("Config Integrity", "OK" if hasattr(config, "BIN_DIR") else "FAIL"))

        # 2. Binary Check
        results.append(("Engine Binary", "OK" if (config.BIN_DIR / "llama-server.exe").exists() else "MISSING"))

        # 3. Port Check
        results.append(("API Port Availability", "OK" if not is_port_active(config.llm_port) else "BUSY"))

        for name, status in results:
            icon = EMOJI["success"] if status == "OK" else EMOJI["error"]
            safe_print(f"{icon} {name:<20}: {status}")

        return all(s == "OK" for _, s in results)


# Legacy shims for backwards compatibility during migration
def prune_zombies(auto_confirm=False):
    return ProcessManager.prune(auto_confirm)


def kill_process_tree(pid):
    return ProcessManager.kill_tree(pid)


def kill_process_by_name(name: str) -> List[int]:
    """Kill processes with this exe name that ZEN_AI_RAG started. Others with the name are left alone."""
    killed: List[int] = []
    if not psutil:
        return killed
    ours = process_ownership.owned_pids(ProcessManager._load_owned_pids())
    for p in psutil.process_iter(["pid", "name"]):
        if p.info["name"] != name or p.info["pid"] not in ours:
            continue
        try:
            p.kill()
            killed.append(p.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return killed


def kill_process_by_port(port: int) -> List[int]:
    """Kill the listener on this port only if ZEN_AI_RAG started it. Others are reported, not touched."""
    killed: List[int] = []
    if not psutil:
        return killed
    ours = process_ownership.owned_pids(ProcessManager._load_owned_pids())
    for conn in psutil.net_connections(kind="inet"):
        if not conn.pid or not conn.laddr or conn.laddr.port != port or conn.status != "LISTEN":
            continue
        if conn.pid not in ours:
            safe_print(
                f"[Guard] Port {port} is held by {process_ownership.describe(conn.pid)}, "
                "which is not recorded as started by ZEN_AI_RAG; leaving it alone.",
                level="warning",
            )
            continue
        try:
            psutil.Process(conn.pid).kill()
            killed.append(conn.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return killed


def trace_log(msg: str, level: str = "info"):
    """Legacy shim."""
    safe_print(f"[Trace] {msg}", level=level)


def format_message_with_attachment(user_query: str, filename: str, content: str) -> str:
    """Formats a user message to include attached file content."""
    import os

    ext = os.path.splitext(filename)[1].lower()
    if "[Binary file:" in content or "[Binary Content]" in content:
        return f"[Attached: {filename}] {user_query}"

    code_extensions = [
        ".py",
        ".js",
        ".html",
        ".css",
        ".json",
        ".cpp",
        ".c",
        ".java",
        ".go",
        ".rs",
        ".ts",
        ".sh",
        ".bat",
    ]
    if ext in code_extensions:
        lang = ext[1:]
        if lang == "py":
            lang = "python"
        context_block = f"I have attached a code file '{filename}'. Please analyze and review its logic:\\n\\n```{lang}\\n{content}\\n```"
    else:
        context_block = (
            f"I have attached a file '{filename}' for context:\\n\\n[Start of File]\\n{content}\\n[End of File]"
        )
    return f"{context_block}\\n\\n{user_query}"


def sanitize_prompt(text: str) -> str:
    """Sanitizes user input to prevent prompt injection."""
    if not text:
        return ""
    forbidden = ["<|im_start|>", "<|im_end|>", "<|system|>", "<|user|>", "<|assistant|>", "[INST]", "[/INST]"]
    for token in forbidden:
        text = text.replace(token, "")
    return text.strip()


def normalize_input(value: str, input_type: str = "url") -> str:
    """Normalizes input (url, path, etc.)."""
    if not value:
        return ""
    value = value.strip().strip('"').strip("'")
    if input_type == "url":
        if value and not value.startswith(("http://", "https://", "file://")):
            if "localhost" in value or "127.0.0.1" in value:
                return f"http://{value}"
            return f"https://{value}"
    elif input_type == "path":
        value = value.replace("/", os.sep).replace("\\", os.sep)
    return value


def safe_extract(zip_path: Path, dest: Path):
    """Secure extraction helper."""
    import zipfile

    with zipfile.ZipFile(zip_path, "r") as z:
        for member in z.namelist():
            target = dest / member
            if not str(target.resolve()).startswith(str(dest.resolve())):
                raise RuntimeError("Security Alert: Zip Slip attempt detected!")
        z.extractall(dest)
