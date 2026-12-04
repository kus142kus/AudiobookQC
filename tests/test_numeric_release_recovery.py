"""Current release must stay safe after retiring old pinned one-off RC recovery."""
from pathlib import Path
import unittest
import yaml

ROOT=Path(__file__).resolve().parents[1]
W=ROOT/'.github'/'workflows'

def workflow(name):
    return yaml.load((W/name).read_text(encoding='utf-8'),Loader=yaml.BaseLoader)

class NumericReleaseContract(unittest.TestCase):
    def test_legacy_recovery_cannot_start_again_after_beta2_published(self):
        # Historical one-off publishers pinned drafts, deleted releases and
        # RC2 source commits. They should NEVER be present in a clean public
        # beta.2 repository, especially the one triggered by every Pages run.
        for obsolete in (
            'recover-tested-2-0-core.yml',
            'recover-ready-release.yml',
            'publish_mac_m4_now.yml',
            'publish_windows_rc2.yml',
            'publish_remaining_platforms_no_rebuild.yml',
            'linux-preview.yml',
            'linux-arm64-preview.yml',
        ):
            with self.subTest(obsolete=obsolete):
                self.assertFalse((W/obsolete).exists())

    def test_release_cleanup_cannot_race_optional_platform_publisher(self):
        obj=workflow('curate-releases.yml')
        self.assertEqual(obj['on']['workflow_run']['workflows'],
                         ['Publish AudiobookQC core automatic',
                          'AudiobookQC — publish verified extra OS packages'])
        # The optional OS publisher is permitted to trigger curation only
        # AFTER the readiness gate confirms every Mac/Windows/Linux asset.
        self.assertIn("steps.readiness.outputs.ready == 'true'",
                      str(obj['jobs']['curate']['steps']))
        self.assertIn("DEFER_CURATION_UNTIL_MAC_WINDOWS_INTEL_LINUX_ALL_VERIFIED",
                      (W/'curate-releases.yml').read_text(encoding='utf-8'))
        # No legacy "open a magic issue" trigger: it could launch a
        # destructive curation on unrelated issue submissions.
        self.assertNotIn('issues', obj['on'])
        self.assertIn("github.event_name == 'workflow_dispatch'",
                      obj['jobs']['curate']['if'])
        self.assertNotIn("AQC_CURATE_VERIFIED_BETA_4",
                         obj['jobs']['curate']['if'])
        self.assertEqual(obj['permissions']['contents'],'write')
        self.assertIn("scripts/curate_releases.py --sha",
                      str(obj['jobs']['curate']['steps']))

    def test_future_publishers_carry_draft_id_across_jobs(self):
        core=(W/'publish-core.yml').read_text(encoding='utf-8')
        full=(W/'publish-all-platforms.yml').read_text(encoding='utf-8')
        self.assertGreaterEqual(core.count('--id-file "$RUNNER_TEMP/aqc-core-draft-id"'),3)
        self.assertIn('release_id: $'+'{{ steps.release.outputs.release_id }}',full)
        self.assertGreaterEqual(full.count('--release-id "$RELEASE_ID"'),2)
        self.assertIn("release_id=int(os.environ['RELEASE_ID'])",full)

if __name__=='__main__':
    unittest.main()
