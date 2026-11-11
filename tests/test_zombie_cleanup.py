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

    def test_start_server_cleanup_logic(self):
        """TDD: Verify start_server() cleans up port BEFORE launching."""
        import start_llm  # import-time bootstrap (pip check); keep it out of module collection

        # This tests the 'Fix' we intend to implement
        with (
            patch("start_llm.kill_process_by_port") as mock_kill_port,
            patch("start_llm.kill_process_by_name") as mock_kill_name,
            patch("start_llm.subprocess.Popen") as mock_popen,
            patch("start_llm.register_process"),
            patch("start_llm.MODEL_PATH") as mock_path,
            patch("start_llm.SERVER_EXE") as mock_exe,
        ):
            mock_path.exists.return_value = True
            mock_exe.exists.return_value = True
            mock_popen.return_value.poll.return_value = None  # Still running

            # We need to break the infinite loop in start_server
            # by making poll() return something after first check
            mock_popen.return_value.poll.side_effect = [None, 0]
            mock_popen.return_value.communicate.return_value = (b"mock out", b"mock err")

            try:
                # We expect start_server to try to kill old instances on port 8001
                # if we add that logic.
                with patch("sys.argv", ["start_llm.py", "--guard-bypass"]):
                    start_llm.start_server()
            except SystemExit:
                pass

            # AT LEAST one of these should be called to prevent port collision
            # Our goal is to ensure kill_process_by_port(8001) happens.
            assert mock_kill_port.called or mock_kill_name.called


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
