"""Release-page curation must never delete anything before a verified Beta."""
import copy
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from scripts import curate_releases as curate


SHA = "a" * 40


def sample_release(id, tag, *, sha=SHA, draft=False, prerelease=True, assets=True):
    names = curate.REQUIRED if assets else curate.REQUIRED[:-1]
    return {
        "id": id, "tag_name": tag, "name": tag, "target_commitish": sha,
        "prerelease": prerelease, "draft": draft,
        "published_at": "2026-12-03T08:00:00Z",
        "assets": [
            {"name": name, "size": 80 if name.endswith(".sha256") else 120000000,
             "state": "uploaded", "digest": "sha256:" + "f" * 64}
            for name in names
        ],
    }


class DummyAPI:
    def __init__(self, *, current=SHA, protected=None):
        self.current = current
        self.protected = protected or sample_release(100, curate.TAG)
        self.old = [
            sample_release(9, "v2.0.0-beta." + "b" * 40),
            sample_release(8, "v1.0.0-rc.2"),
            sample_release(10, "v2.0.0-beta.1"),
            sample_release(11, "v2.0.0-beta.2"),
            sample_release(12, "v2.0.0-beta.3"),
            sample_release(7, "v1.1.0-rc.2", draft=True),
            sample_release(6, "v2.0.0", prerelease=False),
            sample_release(5, "v9.1.1-unknown"),
        ]
        self.calls = []
    def __call__(self, repo, suffix, *, method="GET", fields=None):
        self.calls.append((method, suffix))
        if suffix == "commits/main":
            return {"sha": self.current}
        if suffix == "releases/tags/" + curate.TAG:
            return copy.deepcopy(self.protected)
        if suffix == "releases?per_page=100":
            return copy.deepcopy([self.protected, *self.old])
        if suffix.startswith("releases/") and suffix[9:].isdigit():
            id = int(suffix[9:])
            if method == "PATCH":
                if id != self.protected["id"]:
                    raise ValueError("unexpected patch")
                self.protected.update(fields or {})
                return copy.deepcopy(self.protected)
            if method == "DELETE":
                self.old = [r for r in self.old if r["id"] != id]
                return None
            return copy.deepcopy(next(
                r for r in [self.protected, *self.old] if r["id"] == id))
        if suffix.startswith("git/refs/tags/") and method == "DELETE":
            return None
        raise AssertionError((method, suffix))


class ReleaseCurationTests(unittest.TestCase):
    def test_read_only_default_never_deletes_or_changes_title(self):
        api = DummyAPI()
        with patch.object(curate, "gh_api", side_effect=api):
            plan = curate.curate("kus142kus/AudiobookQC", SHA)
        self.assertEqual(len(plan), 5)
        self.assertFalse(any(m != "GET" for m, path in api.calls))

    def test_refuses_missing_mac_checksum_before_any_mutation(self):
        api = DummyAPI(protected=sample_release(100, curate.TAG, assets=False))
        with patch.object(curate, "gh_api", side_effect=api):
            with self.assertRaisesRegex(RuntimeError, "Missing fully uploaded"):
                curate.curate("kus142kus/AudiobookQC", SHA, apply=True)
        self.assertFalse(any(m != "GET" for m, path in api.calls))

    def test_refuses_stale_release_before_any_mutation(self):
        api = DummyAPI(current="c" * 40)
        with patch.object(curate, "gh_api", side_effect=api):
            with self.assertRaisesRegex(RuntimeError, "main changed"):
                curate.curate("kus142kus/AudiobookQC", SHA, apply=True)
        self.assertFalse(any(m != "GET" for m, path in api.calls))

    def test_only_old_prereleases_deleted_after_validated_success(self):
        api = DummyAPI()
        with patch.object(curate, "gh_api", side_effect=api):
            deleted = curate.curate("kus142kus/AudiobookQC", SHA, apply=True)
        self.assertEqual(set(deleted), {
            "v2.0.0-beta." + "b" * 40, "v1.0.0-rc.2", "v2.0.0-beta.1", "v2.0.0-beta.2", "v2.0.0-beta.3"})
        self.assertEqual(api.protected["name"], curate.TITLE)
        self.assertTrue(any(x["tag_name"] == "v2.0.0" for x in api.old))
        self.assertTrue(any(x["draft"] for x in api.old))
        self.assertTrue(any(x["tag_name"] == "v9.1.1-unknown" for x in api.old))
        self.assertFalse(any(x["tag_name"] in deleted for x in api.old))
        self.assertEqual(len([x for x in api.calls if x[0] == "DELETE"
                              and x[1].startswith("releases/")]), 5)

    def test_curation_always_follows_installer_version_not_old_beta4(self):
        # Actual previous public Beta 7 passed native Mac/Windows packaging,
        # but maintenance mistakenly still demanded a Beta 4 release.
        root = Path(__file__).resolve().parents[1]
        installer = (root / "scripts/build_installer.py").read_text("utf-8")
        workflow = (root / ".github/workflows/curate-releases.yml").read_text("utf-8")
        self.assertIn(f"RELEASE_TAG = '{curate.TAG}'", installer)
        self.assertIn(f"Beta {curate.BETA_NUMBER}", curate.TITLE)
        self.assertIn(f"Beta {curate.BETA_NUMBER}", curate.NOTES)
        self.assertIn("from scripts.curate_releases import TAG", workflow)
        self.assertIn("release=get(f'releases/tags/{TAG}')", workflow)
        self.assertIn("release.get('tag_name')==TAG", workflow)
        self.assertNotIn("AQC_CURATE_VERIFIED_BETA_4", workflow)
        self.assertNotIn("COMPLETE_ALL_OS_BETA_4_READY", workflow)
        self.assertNotIn("Beta 4 release is not ready", (root / 'scripts/curate_releases.py').read_text('utf-8'))

    def test_old_numeric_betas_removed_but_future_betas_are_preserved(self):
        api = DummyAPI()
        api.old.extend([sample_release(13,'v2.0.0-beta.4'),
                        sample_release(14,'v2.0.0-beta.5'),\n                        sample_release(15,'v2.0.0-beta.16')])
        with patch.object(curate, "gh_api", side_effect=api):
            candidates=curate.curate("kus142kus/AudiobookQC", SHA)
        self.assertIn("v2.0.0-beta.4", candidates)
        self.assertIn("v2.0.0-beta.5", candidates)\n        self.assertNotIn("v2.0.0-beta.16", candidates)
        self.assertNotIn(curate.TAG, candidates)
        self.assertTrue(all(call[0]=='GET' for call in api.calls))

    def test_source_pins_short_version_consistently(self):
        root = Path(__file__).resolve().parents[1]
        installer = (root / "scripts/build_installer.py").read_text("utf-8")
        build = (root / ".github/workflows/build.yml").read_text("utf-8")
        core = (root / ".github/workflows/publish-core.yml").read_text("utf-8")
        whole = (root / ".github/workflows/publish-all-platforms.yml").read_text("utf-8")
        self.assertIn("RELEASE_TAG = 'v2.0.0-beta.15'", installer)
        self.assertEqual(build.count("AQC_RELEASE_TAG: v2.0.0-beta.15"), 2)
        self.assertIn("AQC_RELEASE_TAG: v2.0.0-beta.15", core)
        self.assertIn("AQC_RELEASE_TAG: v2.0.0-beta.15", whole)
        self.assertNotIn("AQC_RELEASE_TAG: v2.0.0-beta.${{", build)


if __name__ == "__main__":
    unittest.main()
