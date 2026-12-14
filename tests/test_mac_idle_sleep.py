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

    def test_worker_releases_on_pause_before_first_audio_chunk(self):
        project_id = 'd' * 32
        job = {'id': project_id, 'model': 'fake', 'status': 'ready',
               'text_stored':'book.docx','audio_stored':'voice.mp3',
               'quality_mode': 'none', 'duration':100.,
               'parts': [{'index': 1, 'status': 'pending',
                          'start': 0.0, 'end': 100.0}]}
        guard = Mock(spec=sleep_guard.MacIdleSleepGuard)
        stopped = threading.Event()
        stopped.set()
        with tempfile.TemporaryDirectory() as td, \
             patch.object(worker, 'MacIdleSleepGuard', return_value=guard), \
             patch.object(worker, 'load_job', return_value=job), \
             patch.object(worker, 'save_job'), \
             patch.object(worker, 'job_dir', return_value=Path(td)), \
             patch.object(worker, 'load_model', return_value=object()), \
             patch.object(worker, 'source_text', return_value='слово '*25), \
             patch.object(worker, '_sequential_asr_enabled', return_value=False):
            worker.ACTIVE.add(project_id)
            worker.STOP_FLAGS[project_id] = stopped
            try:
                worker.model_worker(project_id)
                self.assertEqual(job['status'], 'paused')
                self.assertEqual(job['parts'][0]['status'], 'pending')
                self.assertNotIn(project_id, worker.ACTIVE)
                guard.acquire.assert_called_once()
                guard.release.assert_called_once()
            finally:
                worker.STOP_FLAGS.pop(project_id, None)
                worker.ACTIVE.discard(project_id)

    def test_worker_releases_after_successful_completion(self):
        project_id = 'c' * 32
        job = {'id':project_id,'model':'fake','status':'ready',
               'text_stored':'book.docx','audio_stored':'voice.mp3',
               'quality_mode':'none','duration':10.,'compact_reports':True,
               'parts': []}
        guard = Mock(spec=sleep_guard.MacIdleSleepGuard)
        with tempfile.TemporaryDirectory() as td, \
             patch.object(worker, 'MacIdleSleepGuard', return_value=guard), \
             patch.object(worker, 'load_job', return_value=job), \
             patch.object(worker, 'save_job'), \
             patch.object(worker, 'job_dir', return_value=Path(td)), \
             patch.object(worker, 'source_text', return_value='слово '*25), \
             patch.object(worker, 'generate_report') as report, \
             patch.object(worker, '_sequential_asr_enabled', return_value=False):
            worker.ACTIVE.add(project_id)
            worker.STOP_FLAGS[project_id] = threading.Event()
            try:
                worker.model_worker(project_id)
                self.assertEqual(job['status'], 'completed')
                self.assertEqual(job['processed_seconds'], 10.)
                report.assert_called_once()
                guard.acquire.assert_called_once()
                guard.release.assert_called_once()
                self.assertNotIn(project_id, worker.ACTIVE)
            finally:
                worker.STOP_FLAGS.pop(project_id, None)
                worker.ACTIVE.discard(project_id)

    def test_assertion_refusal_keeps_error_status_and_never_reserves_worker(self):
        project_id = 'b' * 32
        job = {'id':project_id, 'status':'ready', 'parts':[]}
        guard = Mock(spec=sleep_guard.MacIdleSleepGuard)
        guard.acquire.side_effect=RuntimeError('test IOKit unavailable')
        with tempfile.TemporaryDirectory() as td, \
             patch.object(worker, 'MacIdleSleepGuard', return_value=guard), \
             patch.object(worker, 'load_job', return_value=job), \
             patch.object(worker, 'save_job'), \
             patch.object(worker, 'job_dir', return_value=Path(td)), \
             patch.object(worker, '_sequential_asr_enabled', return_value=False):
            worker.ACTIVE.add(project_id)
            try:
                worker.model_worker(project_id)
                self.assertEqual(job['status'], 'error')
                self.assertIn('IOKit unavailable', job['message'])
                guard.release.assert_called_once()
                self.assertNotIn(project_id, worker.ACTIVE)
            finally:
                worker.ACTIVE.discard(project_id)
                worker.STOP_FLAGS.pop(project_id, None)

    def test_thread_start_failure_does_not_block_all_future_books(self):
        pid = 'a' * 32
        job = {'id': pid, 'status':'paused'}
        fake_thread=Mock()
        fake_thread.start.side_effect=RuntimeError('native thread failed')
        with patch.object(worker, 'load_job', return_value=job), \
             patch.object(worker.threading, 'Thread', return_value=fake_thread):
            worker.ACTIVE.discard(pid)
            worker.STOP_FLAGS.pop(pid, None)
            try:
                with self.assertRaisesRegex(RuntimeError,'native thread failed'):
                    worker.start(pid)
                self.assertNotIn(pid, worker.ACTIVE)
                self.assertNotIn(pid, worker.STOP_FLAGS)
            finally:
                worker.ACTIVE.discard(pid)
                worker.STOP_FLAGS.pop(pid, None)

    def test_frozen_self_test_checks_real_power_hold_and_three_file_pickers(self):
        runner=(Path(__file__).resolve().parents[1]/'run.py').read_text(encoding='utf-8')
        self.assertIn('_verify_macos_idle_sleep()', runner)
        self.assertIn('AUDIOBOOK_QC_FROZEN_MAC_SLEEP_GUARD_OK', runner)
        self.assertIn("'pickFolder', 'pickAudio', 'pickText'", runner)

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
