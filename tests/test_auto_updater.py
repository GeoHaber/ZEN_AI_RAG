import unittest
from unittest.mock import MagicMock, patch
import os
import json
from pathlib import Path

# We'll assume the auto_updater module will have these functions/classes
# but for the test design, we mock the behavior.


class TestAutoUpdater(unittest.TestCase):
    """TestAutoUpdater class."""

    def setUp(self):
        self.current_version = "b4000"
        self.new_version = "b4100"
        self.mock_release_url = "https://api.github.com/repos/ggerganov/llama.cpp/releases/latest"

    def test_version_comparison(self):
        """Verify that the updater correctly identifies a newer version."""
        from zena_mode.auto_updater import is_newer

        self.assertTrue(is_newer("b4100", "b4000"))
        self.assertFalse(is_newer("b4000", "b4000"))
        self.assertFalse(is_newer("b3900", "b4000"))

    @patch("httpx.Client")
    def test_github_monitor(self, mock_client_class):
        """Simulate fetching the latest release from GitHub."""
        from zena_mode.auto_updater import check_for_updates

        # Mock client context manager
        mock_client = mock_client_class.return_value.__enter__.return_value
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "tag_name": "b4100",
            "html_url": "http://example.com",
            "assets": [{"name": "llama.zip"}],
        }
        mock_client.get.return_value = mock_response

        update_info = check_for_updates(current_tag="b4000")
        self.assertIsNotNone(update_info)
        self.assertEqual(update_info["tag"], "b4100")

    def test_binary_swap_simulation(self):
        """The swap backs up the current binary and moves the new one into place."""
        import tempfile
        from pathlib import Path
        from zena_mode.auto_updater import perform_swap

        with tempfile.TemporaryDirectory() as d:
            target, new = Path(d) / "llama-server.exe", Path(d) / "new_bin.exe"
            target.write_text("v1")
            new.write_text("v2")
            perform_swap(target_path=str(target), new_path=str(new))
            self.assertEqual(target.read_text(), "v2")
            self.assertEqual((Path(d) / "llama-server.bak").read_text(), "v1")
            self.assertFalse(new.exists())

    def test_second_swap_keeps_the_first_backup(self):
        """A backup is never deleted to make room for another (it may be the only working copy)."""
        import tempfile
        from pathlib import Path
        from zena_mode.auto_updater import perform_swap

        with tempfile.TemporaryDirectory() as d:
            target, new = Path(d) / "llama-server.exe", Path(d) / "new_bin.exe"
            target.write_text("v1")
            for version in ("v2", "v3"):
                new.write_text(version)
                perform_swap(target_path=str(target), new_path=str(new))
            self.assertEqual(target.read_text(), "v3")
            self.assertEqual((Path(d) / "llama-server.bak").read_text(), "v1")
            self.assertEqual((Path(d) / "llama-server.bak2").read_text(), "v2")


if __name__ == "__main__":
    unittest.main()
