"""Never prune Actions evidence unless the complete public stable OS release exists."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SCRIPT=Path(__file__).with_name("prune_workflow_runs.py")
SPEC=importlib.util.spec_from_file_location("aqc_actions_history",SCRIPT)
mod=importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name]=mod
SPEC.loader.exec_module(mod)
REPO="kus142kus/AudiobookQC"
SHA="a"*40


def run(rid,status="completed",conclusion="success",workflow=1,sha="b"*40):
    return {"id":rid,"created_at":f"2026-01-{rid%25+1:02d}T12:00:00Z",
            "workflow_id":workflow,"name":"work","status":status,
            "conclusion":conclusion,"head_sha":sha}


def release(complete=True,sha=SHA):
    from scripts import curate_releases as curated
    names=list(curated.REQUIRED)
    for arch in ("x64","ARM64"):
        p=f"AudiobookQC-Linux-{arch}"
        names.extend(n for base in (p+".tar.gz.part01",p+"-INSTALL.sh",p+"-Setup.deb")
                     for n in (base,base+".sha256"))
    if not complete:
        names.remove("AudiobookQC-Mac-Intel.dmg.sha256")
    return {"tag_name":curated.TAG,"target_commitish":sha,
            "draft":False,"prerelease":False,"published_at":"2026-12-14T19:00:00Z",
            "assets":[{"name":n,"state":"uploaded","size":80000,
                       "digest":"sha256:"+"e"*64} for n in names]}


class ActionsCleanupTests(unittest.TestCase):
    def test_pins_active_recent_and_current_release_source_evidence(self):
        rows=[run(i,conclusion="failure" if i%7==0 else "success",
                  workflow=(i%3)+1) for i in range(1,151)]
        rows.append(run(90001,"in_progress",None,workflow=4))
        rows.append(run(25001,sha=SHA))
        kept,delete=mod.classify(rows,protected_sha=SHA)
        ids={x["id"] for x in kept}
        self.assertIn(90001,ids)
        self.assertIn(25001,ids)
        self.assertTrue(len(delete)>5)
        self.assertTrue(all(x["status"]=="completed" for x in delete))

    def test_reject_duplicate_runs(self):
        with self.assertRaisesRegex(RuntimeError,"Duplicate"):
            mod.classify([run(5),run(5)])

    def test_unpublished_or_incomplete_stable_blocks_without_actions_listing(self):
        calls=[]
        def fake(repo,path,method="GET"):
            calls.append((path,method))
            if path=="commits/main":return {"sha":SHA}
            if path=="releases/tags/v2.0.0":return release(complete=False)
            raise AssertionError(path)
        with patch.object(mod,"gh",fake):
            with self.assertRaisesRegex(RuntimeError,"Missing fully uploaded"):
                mod.clean(REPO,apply=True)
        self.assertEqual(calls,[
            ("commits/main","GET"),("releases/tags/v2.0.0","GET")])

    def test_dry_run_never_issues_delete_and_keeps_stable_source(self):
        calls=[]
        rows=[run(i,workflow=1,sha=SHA if i==4 else "b"*40) for i in range(1,115)]
        def fake(repo,path,method="GET"):
            calls.append((path,method))
            if path=="releases/tags/v2.0.0":return release()
            if path=="commits/main":return {"sha":SHA}
            if path.startswith("actions/runs?"):
                return {"workflow_runs":rows[:100] if path.endswith("&page=1") else rows[100:],
                        "total_count":len(rows)}
            raise AssertionError((path,method))
        with patch.object(mod,"gh",fake):
            kept,removed=mod.clean(REPO)
        self.assertEqual(removed,0)
        self.assertTrue(0<kept<len(rows))
        self.assertTrue(all(method=="GET" for path,method in calls))

    def test_noncompleted_old_run_never_deleted(self):
        rows=[run(i) for i in range(1,120)]
        rows[0]=run(1,"waiting",None)
        kept,delete=mod.classify(rows)
        self.assertIn(1,{x["id"] for x in kept})
        self.assertNotIn(1,{x["id"] for x in delete})

    def test_incomplete_release_not_accepted_even_if_tag_stable(self):
        with self.assertRaisesRegex(RuntimeError,"Missing fully uploaded"):
            mod.validate_live_release(release(complete=False),SHA)
        with self.assertRaisesRegex(RuntimeError,"stable public"):
            mod.validate_live_release(release(sha="c"*40),SHA)


if __name__=="__main__":
    unittest.main()
