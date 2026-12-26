import asyncio
import logging
import sys
import tempfile
import threading
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

sys.modules.setdefault("pwd", types.ModuleType("pwd"))
sys.modules["decky"] = types.SimpleNamespace(
    DECKY_USER_HOME=tempfile.gettempdir(), DECKY_PLUGIN_SETTINGS_DIR=tempfile.gettempdir(),
    DECKY_PLUGIN_LOG_DIR=tempfile.gettempdir(), logger=logging.getLogger(), emit=AsyncMock())
import main


class Recording(unittest.IsolatedAsyncioTestCase):
    async def test_incomplete_never_announces_normal_save(self):
        disk = object.__new__(main.DiskRecording)
        disk.closing = threading.Event()
        disk.writer = Mock()
        disk.writer.is_alive.return_value = False
        disk.written = True
        disk.process = Mock(returncode=0)
        disk.error = "Disk too slow"
        disk.capture = Mock()
        disk.capture.publish_file.return_value = "Incomplete.mp4"
        disk.started = datetime.now()
        disk.name, disk.app_id, disk.partial = "Test", "1", Path("partial")
        plugin = main.Plugin()
        plugin.release_years = {}
        with self.assertRaises(main.IncompleteRecording):
            await plugin._finish_recording(disk, None)
        self.assertIn("Incomplete", disk.capture.publish_file.call_args.args[1])
        main.decky.emit.assert_awaited_once_with("recorder_incomplete", plugin.capture_error)

    async def test_clip_keeps_original_game(self):
        plugin = main.Plugin()
        plugin.clipping = plugin.quitting = False
        plugin.capture_lock = asyncio.Lock()
        plugin.settings = {}
        plugin.release_years = {"1": "1999"}
        plugin.get_status = AsyncMock(return_value={})
        plugin._notify_saved = AsyncMock()
        capture = plugin.capture = Mock(name="capture")
        capture.name, capture.app_id = "First", "1"
        def switch(_):
            capture.name, capture.app_id = "Second", "2"
            return main.ClipSnapshot([])
        capture.snapshot_clip.side_effect = switch
        capture.save_clip.return_value = "clip.mp4"
        await plugin.save_recording_clip(12)
        stem = capture.save_clip.call_args.args[1]
        self.assertIn("First (1999)", stem)
        self.assertNotIn("Second", stem)

    def test_folder_states_and_creation(self):
        with tempfile.TemporaryDirectory() as folder:
            parent = Path(folder)
            self.assertEqual(main.inspect_folder(parent)["dirs"], [])
            self.assertTrue(main.inspect_folder(parent / "new")["missing"])
            with self.assertRaises(ValueError):
                main.create_child_folder(parent, "../new")
            with patch.object(main, "check_output_folder"), patch.object(main, "deck_user", return_value={}), patch.object(main.subprocess, "run") as run:
                main.prepare_output_folder(parent)
                run.assert_not_called()
                main.prepare_output_folder(parent / "new", True)
                run.assert_called_once()

    def test_release_requires_expected_uploaded_zip(self):
        release = {"tag_name": "1.2.3", "assets": [{"name": main.RELEASE_ASSET, "state": "uploaded", "size": 12}]}
        self.assertTrue(main.release_status("1.0.0", release)["available"])
        self.assertFalse(main.release_status("1.2.3", release)["available"])
        for changes in [{"assets": []}, {"draft": True}, {"prerelease": True}]:
            with self.assertRaises(ValueError):
                main.release_status("1.0.0", {**release, **changes})
