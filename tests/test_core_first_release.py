"""The stable release is atomic across all supported native desktop targets."""
from pathlib import Path
import unittest
import yaml

ROOT=Path(__file__).resolve().parents[1]


def workflow(name):
    content=(ROOT/'.github/workflows'/name).read_text('utf-8')
    return content,yaml.load(content,Loader=yaml.BaseLoader)


class StableReleaseAutomationTests(unittest.TestCase):
    def test_native_build_is_not_an_incomplete_public_release(self):
        text,obj=workflow('build.yml')
        self.assertIn('target: Windows-x64',text)
        self.assertIn('target: Mac-Apple-Silicon',text)
        self.assertNotIn('\n  release:\n',text)
        self.assertEqual(obj['permissions']['contents'],'read')

    def test_all_platforms_must_match_exact_source_sha(self):
        text,obj=workflow('publish-all-platforms.yml')
        self.assertIn('workflow_run',obj['on'])
        self.assertIn('AudiobookQC — build Windows and Apple Silicon',
                      obj['on']['workflow_run']['workflows'])
        self.assertIn('Audiobook QC - additional platforms PREVIEW',
                      obj['on']['workflow_run']['workflows'])
        self.assertEqual(obj['permissions']['contents'],'write')
        self.assertIn('if sha != requested_sha',text)
        self.assertIn("baseline['head_sha'] != sha",text)
        self.assertIn("needs: [resolve, draft, upload]",text)
        self.assertIn('scripts/release_draft_api.py ensure',text)
        self.assertIn('scripts/release_draft_api.py upload',text)
        self.assertIn('scripts/release_draft_api.py publish',text)
        self.assertIn('scripts/stable_linux_deb.py',text)
        self.assertIn('AQC-Linux-x64-PREVIEW',text)
        self.assertIn('AQC-Linux-ARM64-PREVIEW',text)
        self.assertIn('AQC-Mac-Intel-PREVIEW',text)
        self.assertIn('AudiobookQC-Mac-Intel.dmg',text)
        self.assertIn('AudiobookQC-Linux-x64.tar.gz',text)
        self.assertIn('AudiobookQC-Linux-ARM64.tar.gz',text)
        self.assertIn("release['prerelease'] is not False",text)

    def test_superseded_source_builds_cancel_to_free_ci_capacity(self):
        for name,family in (('build.yml','core'),
                            ('platform-matrix-preview.yml','preview')):
            _,data=workflow(name)
            self.assertEqual(data['concurrency']['group'],
                             'audiobookqc-'+family+'-${{ github.ref }}')
            self.assertEqual(data['concurrency']['cancel-in-progress'],
                             "${{ github.event_name == 'push' }}")

    def test_publisher_changes_trigger_fresh_source_builds(self):
        for name in ('build.yml','platform-matrix-preview.yml'):
            content,_=workflow(name)
            self.assertIn("'.github/workflows/publish-all-platforms.yml'",content)


if __name__=='__main__':
    unittest.main()
