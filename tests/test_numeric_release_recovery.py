"""Release recovery must use exact tested source and numeric GitHub draft ID."""
from pathlib import Path
import unittest
import yaml

ROOT=Path(__file__).resolve().parents[1]
W=ROOT/'.github'/'workflows'

def workflow(name):
    return yaml.load((W/name).read_text(encoding='utf-8'),Loader=yaml.BaseLoader)

class NumericReleaseContract(unittest.TestCase):
    def test_exact_published_build_source_and_id(self):
        obj=workflow('recover-tested-2-0-core.yml')
        self.assertIn('push',obj['on'])
        self.assertEqual(obj['on']['issues']['types'],['opened'])
        self.assertIn("AQC_publish_verified_bca78adf_Mac_release",
                      obj['jobs']['publish-tested-binaries']['if'])
        self.assertEqual(obj['on']['workflow_run']['workflows'],
                         ['pages build and deployment'])
        self.assertIn("github.event.workflow_run.conclusion == 'success'",
                      obj['jobs']['publish-tested-binaries']['if'])
        self.assertIn("github.event_name == 'issues'",
                      obj['jobs']['publish-tested-binaries']['if'])
        self.assertEqual(obj['permissions']['contents'],'write')
        job=obj['jobs']['publish-tested-binaries']
        env=job['env']
        self.assertEqual(env['SOURCE_SHA'],'bca78adf90c12b6b003d8d626410d52a782b571d')
        self.assertEqual(env['CORE_RUN'],'46915512553')
        self.assertEqual(env['RELEASE_ID'],'466608049')
        self.assertEqual(env['TAG'],'v2.0.0-beta.'+env['SOURCE_SHA'])
        steps='\\n'.join(str(s.get('run','')) for s in job['steps'])
        for snippet in ('git merge-base --is-ancestor','actions/runs/$CORE_RUN',
                        'releases/$RELEASE_ID',
                        'scripts/check_release_assets.py --verify',
                        'release/AQC-Setup.exe','release/AQC-Model.zip',
                        'release/AudiobookQC-Mac.dmg',
                        'scripts/release_draft_api.py upload',
                        'scripts/release_draft_api.py publish',
                        '--release-id "$RELEASE_ID"','--local release'):
            self.assertIn(snippet,steps)
        downloads=[s for s in job['steps'] if 'download-artifact@v4' in s.get('uses','')]
        self.assertEqual(len(downloads),1)
        self.assertEqual(downloads[0]['with']['run-id'],'46915512553')
        self.assertEqual(downloads[0]['with']['pattern'],'AQC-*')
        self.assertEqual(downloads[0]['if'],"steps.need.outputs.publish == 'true'")
        self.assertIn("VERIFIED_RELEASE_ALREADY_PUBLIC",steps)
        self.assertIn('draft=$(gh api',steps)

    def test_future_publishers_carry_draft_id_across_jobs(self):
        core=(W/'publish-core.yml').read_text(encoding='utf-8')
        full=(W/'publish-all-platforms.yml').read_text(encoding='utf-8')
        self.assertGreaterEqual(core.count('--id-file "$RUNNER_TEMP/aqc-core-draft-id"'),3)
        self.assertIn('release_id: $'+'{{ steps.release.outputs.release_id }}',full)
        self.assertGreaterEqual(full.count('--release-id "$RELEASE_ID"'),2)
        self.assertIn("release_id=int(os.environ['RELEASE_ID'])",full)

if __name__=='__main__':
    unittest.main()
