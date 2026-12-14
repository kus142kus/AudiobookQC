"""Delete obsolete beta tags only after a fully verified public stable release."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch
from scripts import curate_releases as curate

SHA="a"*40


def sample_release(id,tag,*,prerelease=True,draft=False,valid=True,sha=SHA):
    names=list(curate.REQUIRED)
    for arch in ("x64","ARM64"):
        prefix=f"AudiobookQC-Linux-{arch}"
        for stem in (prefix+".tar.gz.part01",prefix+"-INSTALL.sh",
                     prefix+"-Setup.deb"):
            names += [stem,stem+".sha256"]
    if not valid:
        names.remove("AudiobookQC-Mac-Intel.dmg.sha256")
    return {"id":id,"tag_name":tag,"name":tag,"target_commitish":sha,
            "prerelease":prerelease,"draft":draft,
            "published_at":"2026-12-14T12:00:00Z",
            "assets":[{"name":n,"size":80 if n.endswith(".sha256") else 120000000,
                       "state":"uploaded","digest":"sha256:"+"f"*64} for n in names]}


class DummyAPI:
    def __init__(self,*,current=SHA,protected=None):
        self.current=current
        self.protected=protected or sample_release(100,curate.TAG,prerelease=False)
        self.old=[
            sample_release(10,"v2.0.0-beta.4"),
            sample_release(11,"v2.0.0-beta.8"),
            sample_release(12,"v2.0.0-beta.15"),
            sample_release(13,"v2.0.0-beta."+"b"*40),
            sample_release(14,"v1.0.0-rc.2"),
            sample_release(15,"v2.1.0",prerelease=False),
            sample_release(16,"v2.0.1-unknown"),
            sample_release(17,"v2.0.0-beta.17",draft=True),
        ]
        self.calls=[]
        self.patch_fields=[]
        self.protected["body"]="Detailed platform installation and support URLs"
    def __call__(self,repo,suffix,*,method="GET",fields=None):
        self.calls.append((method,suffix))
        if suffix=="commits/main": return {"sha":self.current}
        if suffix=="releases/tags/"+curate.TAG: return copy.deepcopy(self.protected)
        if suffix=="releases?per_page=100":return copy.deepcopy([self.protected,*self.old])
        if suffix.startswith("releases/") and suffix[9:].isdigit():
            id=int(suffix[9:])
            if method=="PATCH":
                if id!=100:raise ValueError("Unexpected patch")
                self.patch_fields.append(fields)
                self.protected.update(fields or {})
                return copy.deepcopy(self.protected)
            if method=="DELETE":
                self.old=[x for x in self.old if x["id"]!=id]
                return None
            return copy.deepcopy(next(q for q in [self.protected,*self.old] if q["id"]==id))
        if suffix.startswith("git/refs/tags/") and method=="DELETE": return None
        raise AssertionError((method,suffix))


class SafeStableCurationTests(unittest.TestCase):
    def test_is_stable_not_beta_and_read_only_by_default(self):
        self.assertEqual(curate.TAG,"v2.0.0")
        api=DummyAPI()
        with patch.object(curate,"gh_api",side_effect=api):
            plan=curate.curate("kus142kus/AudiobookQC",SHA)
        self.assertEqual(len(plan),5)
        self.assertIn("v2.0.0-beta.15",plan)
        self.assertTrue(all(op=="GET" for op,_ in api.calls))

    def test_blocks_missing_intel_or_linux_files_without_deletion(self):
        invalid=sample_release(100,curate.TAG,prerelease=False,valid=False)
        api=DummyAPI(protected=invalid)
        with patch.object(curate,"gh_api",side_effect=api):
            with self.assertRaisesRegex(RuntimeError,"Missing fully uploaded"):
                curate.curate("kus142kus/AudiobookQC",SHA,apply=True)
        self.assertTrue(all(op=="GET" for op,_ in api.calls))

    def test_blocks_beta_marked_stable_tag_or_stale_commit(self):
        api=DummyAPI(protected=sample_release(100,curate.TAG,prerelease=True))
        with patch.object(curate,"gh_api",side_effect=api):
            with self.assertRaisesRegex(RuntimeError,"stable public"):
                curate.curate("kus142kus/AudiobookQC",SHA,apply=True)
        api=DummyAPI(current="c"*40)
        with patch.object(curate,"gh_api",side_effect=api):
            with self.assertRaisesRegex(RuntimeError,"main changed"):
                curate.curate("kus142kus/AudiobookQC",SHA,apply=True)

    def test_deletes_only_old_betas_after_full_verified_stable_release(self):
        api=DummyAPI()
        with patch.object(curate,"gh_api",side_effect=api):
            deleted=curate.curate("kus142kus/AudiobookQC",SHA,apply=True)
        self.assertEqual(set(deleted),{"v2.0.0-beta.4","v2.0.0-beta.8",
             "v2.0.0-beta.15","v2.0.0-beta."+"b"*40,"v1.0.0-rc.2"})
        self.assertEqual(api.protected["name"],curate.TITLE)
        self.assertEqual(api.protected["body"],"Detailed platform installation and support URLs")
        self.assertTrue(all(fields is None or "body" not in fields for fields in api.patch_fields))
        self.assertTrue(any(x["tag_name"]=="v2.1.0" for x in api.old))
        self.assertTrue(any(x["draft"] for x in api.old))
        self.assertEqual(sum(m=="DELETE" and p.startswith("releases/") for m,p in api.calls),5)

    def test_full_release_workflow_is_the_only_curation_trigger(self):
        workflow=(Path(__file__).resolve().parents[1]/
                  ".github/workflows/curate-releases.yml").read_text("utf-8")
        self.assertIn("AudiobookQC — publish stable release for every verified OS",workflow)
        self.assertIn("scripts/curate_releases.py --sha",workflow)


if __name__=="__main__":
    unittest.main()
