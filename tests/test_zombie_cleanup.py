"""
TDD: Zombie Cleanup and Port Conflict Resolution
===============================================
Tests that start_llm.py can handle "zombie" processes and port conflicts.
"""

import pytest
import os
import sys
import socket
import psutil
import time
import subprocess
from pathlib import Path
from unittest.mock import patch, MagicMock

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from utils import is_port_active


class TestZombieCleanup:
    """Tests for identifying and resolving zombie/orphan processes."""

    @staticmethod
    def _listener():
        """A real dummy listener on a free port; returns (proc, port)."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        # accept-and-close loop: a never-accepting listen(1) backlog makes later probes time out
        script = (
            f"import socket; s=socket.socket(); s.bind(('127.0.0.1', {port})); s.listen(8)\n"
            "while True:\n    c, _ = s.accept(); c.close()"
        )
        proc = subprocess.Popen([sys.executable, "-c", script], stderr=subprocess.PIPE, shell=False)
        deadline = time.time() + 10
        while not is_port_active(port) and time.time() < deadline and proc.poll() is None:
            time.sleep(0.1)
        assert is_port_active(port) is True, (proc.poll(), proc.stderr.read()[:500] if proc.poll() is not None else "")
        return proc, port

    def test_kill_process_by_port_kills_only_registered_listener(self, tmp_path, monkeypatch):
        """kill_process_by_port stops a listener we registered and leaves an unregistered one alone."""
        from utils import ProcessManager, kill_process_by_port

        monkeypatch.setattr(ProcessManager, "_OWNED_PIDS_FILE", tmp_path / ".zenai_owned_pids.json")
        ours, our_port = self._listener()
        theirs, their_port = self._listener()
        try:
            ProcessManager.register_owned_pid(ours.pid, port=our_port)

            assert kill_process_by_port(their_port) == []
            # the listener may be the venv launcher's child interpreter, not ours.pid itself
            ours_tree = {ours.pid} | {c.pid for c in psutil.Process(ours.pid).children(recursive=True)}
            killed = kill_process_by_port(our_port)
            assert killed and set(killed) <= ours_tree, (killed, ours_tree)

            deadline = time.time() + 10
            while is_port_active(our_port) and time.time() < deadline:
                time.sleep(0.1)
            assert is_port_active(our_port) is False
            assert theirs.poll() is None, "an unregistered listener was killed"
            assert is_port_active(their_port) is True
        finally:
            for p in (ours, theirs):
                try:
                    p.kill()
                except Exception:
                    pass

    @pytest.mark.parametrize("skip_prune", ["0", "1"])
    def test_startup_prunes_owned_processes_before_the_server_starts(self, monkeypatch, skip_prune):
        """main() clears stale processes it recorded before starting the server; ZENA_SKIP_PRUNE=1 skips it."""
        import asyncio

        import start_llm  # safe: dependency install, config dialogs run only when launched as a script

        calls = []
        monkeypatch.setenv("ZENA_SKIP_PRUNE", skip_prune)
        monkeypatch.setattr(start_llm, "prune_zombies", lambda **kw: calls.append(("prune", kw)) or True)
        monkeypatch.setattr(start_llm, "atomic_update_check", lambda: None)

        async def smoke():
            return True

        monkeypatch.setattr(start_llm.DiagnosticRunner, "run_smoke_test", staticmethod(smoke))
        fake_server = MagicMock()
        fake_server.start_server.side_effect = lambda: calls.append(("start_server", None))
        with patch.dict(sys.modules, {"zena_mode.server": fake_server}), patch("zena_mode.server", fake_server, create=True):
            import zena_mode

            monkeypatch.setattr(zena_mode, "server", fake_server, raising=False)
            asyncio.run(start_llm.main())

        expected = [("start_server", None)] if skip_prune == "1" else [("prune", {"auto_confirm": True}), ("start_server", None)]
        assert calls == expected


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
