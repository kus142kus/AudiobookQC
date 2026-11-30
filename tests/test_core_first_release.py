"""Core Mac/Windows prerelease must not wait for experimental Linux/Intel."""
from pathlib import Path
import unittest

import yaml

ROOT=Path(__file__).resolve().parents[1]
def workflow(name):
    data=(ROOT/'.github'/'workflows'/name).read_text('utf-8')
    return data, yaml.load(data,Loader=yaml.BaseLoader)


class CoreFirstPublishContract(unittest.TestCase):
    def test_core_release_from_verified_native_build_only(self):
        text, obj=workflow('publish-core.yml')
        self.assertIn('workflow_run',obj['on'])
        self.assertEqual(obj['permissions']['contents'],'write')
        self.assertIn("github.event.workflow_run.conclusion == 'success'",
                      obj['jobs']['publish']['if'])
        self.assertIn("github.event.workflow_run.head_branch == 'main'",
                      obj['jobs']['publish']['if'])
        self.assertIn('github.event.workflow_run.id',text)
        self.assertIn('scripts/check_release_assets.py --verify',text)
        self.assertIn('AQC-Setup.exe',text)
        self.assertIn('AQC-Model.zip',text)
        self.assertIn('AudiobookQC-Mac.dmg',text)
        self.assertIn('scripts/release_draft_api.py ensure',text)
        self.assertIn('scripts/release_draft_api.py upload',text)
        self.assertIn('scripts/release_draft_api.py publish',text)
        self.assertIn('--local release',text)
        self.assertNotIn('Linux-x64',text)
        self.assertNotIn('needs: preview',text)

    def test_matching_extras_can_follow_already_public_core(self):
        text, obj=workflow('publish-all-platforms.yml')
        self.assertEqual(obj['concurrency']['group'],'audiobookqc-release-publish')
        core,_=workflow('publish-core.yml')
        self.assertIn('group: audiobookqc-release-publish',core)
        self.assertIn("if sha != requested_sha",text)
        self.assertIn("baseline['head_sha'] != sha",text)
        self.assertIn('scripts/release_draft_api.py ensure',text)
        self.assertIn('scripts/release_draft_api.py upload',text)
        self.assertIn('scripts/release_draft_api.py publish',text)
        self.assertIn('--file "$item"',text)
        self.assertIn('scripts/release_chunks.py',text)

    def test_old_automatic_runs_cancel_to_free_ci_capacity(self):
        for name, family in (('build.yml','core'),
                             ('platform-matrix-preview.yml','preview')):
            _, obj=workflow(name)
            self.assertEqual(obj['concurrency']['group'],
                             'audiobookqc-'+family+'-${{ github.ref }}')
            self.assertEqual(obj['concurrency']['cancel-in-progress'],
                             "${{ github.event_name == 'push' }}")

    def test_rebuild_on_core_publisher_update(self):
        for name in ('build.yml','platform-matrix-preview.yml'):
            text,_=workflow(name)
            self.assertIn("'.github/workflows/publish-core.yml'",text)
            self.assertIn("'.github/workflows/publish-all-platforms.yml'",text)


if __name__=='__main__':
    unittest.main()
