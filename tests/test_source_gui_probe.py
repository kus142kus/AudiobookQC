"""The CI GUI gate must require real marker and zero exit, and kill hangs."""
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts import source_gui_probe as probe


class FakeProcess:
    def __init__(self, mode):
        self.mode=mode
    def wait(self, *, timeout):
        assert timeout == 120
        if self.mode == "hang":
            raise subprocess.TimeoutExpired(cmd=["run.py"], timeout=timeout)
        return 0 if self.mode != "error" else 1


class BoundedNativeSourceGUIContract(unittest.TestCase):
    def execute(self,mode):
        def fake_popen(args, *, cwd, env, stdout, stderr, **kwargs):
            self.assertEqual(args[-1], "--smoke-gui")
            self.assertEqual(Path(cwd),probe.ROOT)
            if mode != "missing":
                Path(env["AUDIOBOOK_QC_SMOKE_LOG"]).write_text(
                    "AQC_PYTHON_BOOTSTRAP\nAQC_GUI_SMOKE_OK\n",encoding="utf-8")
            return FakeProcess(mode)
        with patch.object(probe.subprocess,"Popen",side_effect=fake_popen), \
             patch.object(probe,"_terminate_process_tree") as terminate:
            if mode == "ok":
                probe.verify_source_gui()
                terminate.assert_not_called()
            elif mode == "hang":
                with self.assertRaisesRegex(RuntimeError, "timed out"):
                    probe.verify_source_gui()
                terminate.assert_called_once()
            else:
                with self.assertRaisesRegex(RuntimeError, "GUI preflight failed"):
                    probe.verify_source_gui()
                terminate.assert_not_called()

    def test_idle_gui_close_does_not_start_portaudio(self):
        # The normal window-closed event calls ClipPlayer.stop even before
        # audio was loaded. This must not import/start an audio backend.
        import sys
        from unittest.mock import Mock
        from audiobook_qc.desktop import ClipPlayer
        backend = Mock()
        with patch.dict(sys.modules, {"sounddevice": backend}):
            player = ClipPlayer()
            player.stop()
            self.assertIsNone(player.started_at)
            backend.stop.assert_not_called()

    def test_real_playback_is_still_stopped_on_window_close(self):
        import sys
        import time
        from unittest.mock import Mock
        from audiobook_qc.desktop import ClipPlayer
        backend = Mock()
        with patch.dict(sys.modules, {"sounddevice": backend}):
            player = ClipPlayer()
            player.is_playing = True
            player.started_at = time.monotonic()
            player.length = 5
            player.stop()
            backend.stop.assert_called_once()
            self.assertFalse(player.is_playing)

    def test_requires_dom_and_python_bridge_success(self):
        self.execute("ok")

    def test_disallows_zero_exit_without_real_gui_marker(self):
        self.execute("missing")

    def test_refuses_nonzero_exit_even_with_gui_marker(self):
        self.execute("error")

    def test_kills_native_hung_process_tree_and_blocks_release(self):
        self.execute("hang")


if __name__=="__main__":
    unittest.main()
