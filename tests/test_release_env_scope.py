"""Release-tag env must affect only actual packaging, never independent tests.

An accidental job-wide override made 4 existing release version tests fail on
Windows and Mac, blocking all installations despite otherwise valid code.
"""
from pathlib import Path
import os
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / '.github/workflows/build.yml').read_text(encoding='utf-8')


class BuildReleaseEnvironmentTests(unittest.TestCase):
    def test_job_does_not_override_source_release_contract(self):
        before_release_job = WORKFLOW.split('\n  release:\n',1)[0]
        build_header = before_release_job.split('\n    strategy:\n',1)[0]
        self.assertNotIn('AQC_RELEASE_TAG:', build_header)
        # Regression tests must execute without an overriding tag.
        tests_step = before_release_job.split('      - name: Run source unit and integration tests',1)[1]
        tests_step = tests_step.split('      - name:',1)[0]
        self.assertNotIn('AQC_RELEASE_TAG:', tests_step)

    def test_windows_package_matches_publisher_tag(self):
        before_release_job, release_job = WORKFLOW.split('\n  release:\n',1)
        prepare = before_release_job.split('      - name: Prepare Windows model ZIP and application core automatically',1)[1]
        prepare = prepare.split('      - name:',1)[0]
        self.assertIn("AQC_RELEASE_TAG: v2.0.0-beta.${{ github.sha }}",prepare)
        self.assertIn("run: python scripts/build_installer.py --prepare",prepare)
        self.assertIn("AQC_RELEASE_TAG: v2.0.0-beta.${{ github.sha }}",release_job)

    def test_source_default_still_passes_offline_release_contract(self):
        from scripts.verify_release_contract import check
        from scripts.build_installer import RELEASE_TAG
        saved = os.environ.pop('AQC_RELEASE_TAG',None)
        try:
            self.assertEqual(check(),RELEASE_TAG)
        finally:
            if saved is not None:
                os.environ['AQC_RELEASE_TAG'] = saved


if __name__ == '__main__':
    unittest.main()
