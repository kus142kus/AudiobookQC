"""No-source-deletion tests for merged-PR branch cleanup."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).with_name("prune_merged_branches.py")
SPEC = importlib.util.spec_from_file_location("aqc_prune_merged", SCRIPT)
prune_module = importlib.util.module_from_spec(SPEC)
import sys
sys.modules[SPEC.name] = prune_module
SPEC.loader.exec_module(prune_module)

REPO = "kus142kus/AudiobookQC"
MAIN_SHA = "e" * 40


def br(name, sha="a" * 40, protected=False):
    return {"name": name, "commit": {"sha": sha}, "protected": protected}


def pr(name, *, sha="a" * 40, merged=True, state="closed", number=4,
       base="main"):
    return {"number": number, "state": state,
            "merged_at": "2026-12-03T08:00:00Z" if merged else None,
            "head": {"ref": name, "sha": sha,
                     "repo": {"full_name": REPO}},
            "base": {"ref": base}}


class BranchMaintenanceTests(unittest.TestCase):
    def fixtures(self):
        return [
            br("main", MAIN_SHA), br("fix/merged-yes"),
            br("fix/still-open"), br("fix/changed", "b"*40),
            br("release/preserved", "c"*40), br("ci/protected", protected=True),
            br("unknown/legacy"), br("fix/unreviewed")
        ], [
            pr("fix/merged-yes"),
            pr("fix/still-open", merged=False, state="open", number=5),
            pr("fix/changed", number=6),
            pr("release/preserved", merged=False, number=7),
            pr("ci/protected", number=8),
        ]

    def test_only_exact_tip_from_merged_pr_is_scheduled(self):
        branches, prs = self.fixtures()
        targets = prune_module.choose(branches, prs, REPO)
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].name, "fix/merged-yes")

    def test_moved_branch_is_not_deleted(self):
        branches, prs = self.fixtures()
        branches[1]["commit"]["sha"] = "f"*40
        self.assertEqual(prune_module.choose(branches, prs, REPO), [])

    def test_dry_run_never_executes_delete(self):
        branches, prs = self.fixtures()
        calls = []
        def fake(repo, endpoint, method="GET"):
            calls.append((endpoint, method))
            if endpoint == "branches/main":
                return {"commit": {"sha": MAIN_SHA}}
            if endpoint.startswith("branches?"):
                return branches
            if endpoint.startswith("pulls?"):
                return prs
            raise AssertionError(endpoint)
        with patch.object(prune_module, "gh", fake):
            plan = prune_module.prune(REPO, apply=False)
        self.assertEqual(len(plan), 1)
        self.assertTrue(all(method == "GET" for endpoint, method in calls))

    def test_live_branch_sha_mismatch_stops_before_delete(self):
        branches, prs = self.fixtures()
        calls = []
        def fake(repo, endpoint, method="GET"):
            calls.append((endpoint, method))
            if endpoint == "branches/main":
                return {"commit": {"sha": MAIN_SHA}}
            if endpoint.startswith("branches?"):
                return branches
            if endpoint.startswith("pulls?"):
                return prs
            if endpoint == "branches/fix/merged-yes":
                return br("fix/merged-yes", "d"*40)
            raise AssertionError(endpoint)
        with patch.object(prune_module, "gh", fake):
            with self.assertRaisesRegex(RuntimeError, "changed"):
                prune_module.prune(REPO, apply=True)
        self.assertTrue(all(method == "GET" for endpoint, method in calls))


if __name__ == "__main__":
    unittest.main()
