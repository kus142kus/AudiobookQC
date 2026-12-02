"""AudiobookQC 2.0 beta: release identity and safe default review contract.

This does not claim GigaAM v4 integration or a benchmarked error recall.
"""
import re
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
# This test must work in the full native build where PYTHONPATH is NOT set.
# All of the core build matrix (Mac, Windows, Linux) was blocked by the
# previous top-level import before the frozen app could be created.
sys.path.insert(0,str(ROOT/'src'))
from audiobook_qc import __version__
def read(path):
    return (ROOT/path).read_text('utf-8')


class BetaReleaseTests(unittest.TestCase):
    def test_user_visible_version_matches_source(self):
        self.assertEqual(__version__, '2.0.0b1')
        self.assertIn('2.0 Beta',read('web/index.html'))
        self.assertIn('2.0 Beta',read('src/audiobook_qc/desktop.py'))

    def test_all_builds_and_publishers_use_same_v2_source_tag(self):
        expected={
            '.github/workflows/build.yml':
                'v2.0.0-beta.${{ github.sha }}',
            '.github/workflows/publish-core.yml':
                'v2.0.0-beta.${{ github.event.workflow_run.head_sha }}',
            '.github/workflows/publish-all-platforms.yml':
                'v2.0.0-beta.${{ needs.resolve.outputs.source_sha }}',
        }
        for path,tag in expected.items():
            with self.subTest(path=path):
                data=read(path)
                self.assertIn(tag,data)
                self.assertNotIn('v1.1.0-rc.${{',data)

    def test_optional_tk_view_no_longer_promotes_budget_guesses(self):
        data=read('src/audiobook_qc/desktop.py')
        start=data.index('    def render_issues(self):')
        end=data.index('    def resume_job(self):',start)
        section=data[start:end]
        self.assertIn("issue.get('dual_confirmed') is not True",section)
        self.assertIn("issue.get('boundary_candidate')",section)
        self.assertNotIn("issue.get('verification_skip') != 'budget'",section)
        self.assertIn('self.show_uncertain.get()',section)

    def test_release_api_retains_checksum_and_draft_gates(self):
        data=read('scripts/release_draft_api.py')
        self.assertIn('for attempt in range(7)',data)
        self.assertIn('time.sleep(2)',data)
        self.assertIn('verify_core(fresh, local=local, known=known)',data)
        self.assertIn('upload_file',data)
        self.assertIn("'--upload-file',str(path)",data)


if __name__ == '__main__':
    unittest.main()
