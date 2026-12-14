"""Night-long audiobook jobs must not let macOS idle-sleep mid-analysis."""
from __future__ import annotations

import ctypes
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from audiobook_qc import sleep_guard
from audiobook_qc import worker


class MacIdleSleepGuardContract(unittest.TestCase):
    def test_non_mac_never_loads_apple_frameworks(self):
        with patch.object(sleep_guard, '_is_macos', return_value=False), \
             patch.object(sleep_guard, '_create_macos_assertion') as create:
            guard = sleep_guard.MacIdleSleepGuard()
            self.assertFalse(guard.acquire())
            guard.release()
            create.assert_not_called()

    def test_native_apple_assertion_binds_correct_type_releases_after_job(self):
        core = Mock()
        iokit = Mock()
        core.CFStringCreateWithCString.side_effect = [101, 202]
        iokit.IOPMAssertionCreateWithName.side_effect = (
            lambda typ, level, reason, result: (
                setattr(result._obj, 'value', 789) or 0))
        iokit.IOPMAssertionRelease.return_value = 0
        with patch.object(sleep_guard, '_is_macos', return_value=True), \
             patch.object(sleep_guard.ctypes, 'CDLL', side_effect=[
                 core, iokit
             ]):
            guard = sleep_guard.MacIdleSleepGuard()
            self.assertTrue(guard.acquire())
            self.assertTrue(guard.acquire())
            iokit.IOPMAssertionCreateWithName.assert_called_once()
            self.assertEqual(iokit.IOPMAssertionCreateWithName.call_args.args[1], 1)
            names = [call.args[1] for call in core.CFStringCreateWithCString.call_args_list]
            self.assertEqual(names, [b'PreventUserIdleSystemSleep',
                                     b'AudiobookQC: audiobook narration verification'])
            self.assertEqual(core.CFRelease.call_count, 2)
            guard.release()
            guard.release()
        iokit.IOPMAssertionRelease.assert_called_once()
        self.assertEqual(iokit.IOPMAssertionRelease.call_args.args[0].value, 789)

    def test_power_manager_failure_is_visible_not_silently_ignored(self):
        with patch.object(sleep_guard, '_is_macos', return_value=True), \
             patch.object(sleep_guard, '_create_macos_assertion',
                          side_effect=OSError('power assertion denied')):
            guard = sleep_guard.MacIdleSleepGuard()
            with self.assertRaisesRegex(RuntimeError, 'не оставить ночной анализ без защиты'):
                guard.acquire()
            guard.release()

    def test_worker_releases_on_model_load_failure_and_removes_active(self):
        project_id = 'e' * 32
        job = {'id': project_id, 'model': 'fake', 'status': 'ready',
               'parts': [{'index': 1, 'status': 'pending'}]}
        guard = Mock(spec=sleep_guard.MacIdleSleepGuard)
        with tempfile.TemporaryDirectory() as td, \
             patch.object(worker, 'MacIdleSleepGuard', return_value=guard), \
             patch.object(worker, 'load_job', return_value=job), \
             patch.object(worker, 'save_job'), \
             patch.object(worker, 'job_dir', return_value=Path(td)), \
             patch.object(worker, 'load_model', side_effect=RuntimeError('test model failure')), \
             patch.object(worker, '_sequential_asr_enabled', return_value=False):
            worker.ACTIVE.add(project_id)
            try:
                worker.model_worker(project_id)
                self.assertEqual(job['status'], 'error')
                self.assertNotIn(project_id, worker.ACTIVE)
                self.assertIn('test model failure', (Path(td) / 'error.log').read_text())
                guard.acquire.assert_called_once()
                guard.release.assert_called_once()
            finally:
                worker.ACTIVE.discard(project_id)
                worker.STOP_FLAGS.pop(project_id, None)

    @unittest.skipUnless(__import__('sys').platform == 'darwin',
                         'Requires actual macOS IOKit power management')
    def test_real_macos_acquire_and_release(self):
        guard = sleep_guard.MacIdleSleepGuard()
        try:
            self.assertTrue(guard.acquire())
            self.assertIsNotNone(guard._handle)
        finally:
            guard.release()
        self.assertIsNone(guard._handle)


if __name__ == '__main__':
    unittest.main()
