"""Safeguards for permanent GitHub Actions run deletion."""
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


def run(rid, status="completed", conclusion="success", workflow=1):
    return {"id":rid,"created_at":f"2026-01-{rid%25+1:02d}T12:00:00Z",
            "workflow_id":workflow,"name":"work","status":status,
            "conclusion":conclusion}


def release():
    return {"tag_name":"v2.0.0-beta.4","draft":False,"prerelease":True,
            "assets":[{"name":n,"state":"uploaded","size":80000,
                       "digest":"sha256:"+"e"*64}
                      for base in ("AQC-Setup.exe","AQC-Model.zip",
                                   "AudiobookQC-Mac.dmg")
                      for n in (base,base+".sha256")]}


class ActionsCleanupTests(unittest.TestCase):
    def test_pins_active_and_important_native_and_success_failure_evidence(self):
        rows=[run(i, conclusion="failure" if i%7==0 else "success",
                  workflow=(i%3)+1) for i in range(1,151)]
        rows.append(run(90001,"in_progress",None,workflow=4))
        rows.append(run(47080594094))
        rows.append(run(47080594078))
        kept,delete=mod.classify(rows)
        ids={x["id"] for x in kept}
        self.assertIn(90001,ids)
        self.assertIn(47080594094,ids)
        self.assertIn(47080594078,ids)
        self.assertTrue(len(delete)>5)
        self.assertTrue(all(x["status"]=="completed" for x in delete))

    def test_reject_duplicate_runs(self):
        with self.assertRaisesRegex(RuntimeError,"Duplicate"):
            mod.classify([run(5),run(5)])

    def test_public_release_absent_blocks_before_listing_or_deletion(self):
        calls=[]
        def fake(repo,path,method="GET"):
            calls.append((path,method))
            if path=="releases/tags/v2.0.0-beta.4":
                return {**release(),"draft":True}
            raise AssertionError(path)
        with patch.object(mod,"gh",fake):
            with self.assertRaisesRegex(RuntimeError,"Verified public"):
                mod.clean(REPO,apply=True)
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0][1],"GET")

    def test_dry_run_never_issues_delete(self):
        calls=[]
        rows=[run(i,workflow=1) for i in range(1,115)]
        def fake(repo,path,method="GET"):
            calls.append((path,method))
            if path=="releases/tags/v2.0.0-beta.4":
                return release()
            if path=="commits/main":return {"sha":"a"*40}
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


if __name__=="__main__":
    unittest.main()
