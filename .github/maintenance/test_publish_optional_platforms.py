"""Tests for optional-platform *packaging only*, no download and no upload."""
import importlib.util
import io
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
SCRIPT=Path(__file__).with_name("publish_verified_previews.py")
SPEC=importlib.util.spec_from_file_location("aqc_optional_publisher",SCRIPT)
mod=importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name]=mod
SPEC.loader.exec_module(mod)

from scripts.release_chunks import prepare,sidecar,digest


class OptionalPlatformTests(unittest.TestCase):
    def make_archive(self,folder,platform):
        name=f"AudiobookQC-Linux-{platform}-PREVIEW.tar.gz"
        archive=folder/name
        with tarfile.open(archive,mode="w:gz") as tar:
            blob=b"#!/bin/bash\nexit 0\n"
            info=tarfile.TarInfo("AudiobookQC/AudiobookQC")
            info.size=len(blob)
            info.mode=0o755
            tar.addfile(info,io.BytesIO(blob))
        sidecar(archive)
        return archive

    def test_linux_setup_has_gui_launcher_and_robust_checksum(self):
        for platform in ("x64","ARM64"):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as td:
                folder=Path(td)
                archive=self.make_archive(folder,platform)
                generated=prepare(archive,mod.TAG,mod.REPO,chunk_size=12)
                installer=next(x for x in generated if x.name.endswith("INSTALL.sh"))
                signature=mod.create_linux_launcher(installer,archive,mod.TAG)
                text=installer.read_text(encoding="utf-8")
                self.assertIn("sha256sum -c --status",text)
                self.assertIn("audiobookqc-preview.desktop",text)
                self.assertIn("Exec=\"$HOME/.local/opt/AudiobookQC/AudiobookQC\"",text)
                self.assertIn(signature,text)
                self.assertEqual(sidecar(installer).read_text().split()[0],digest(installer))

    @unittest.skipUnless(shutil.which("dpkg-deb"),"dpkg-deb unavailable")
    def test_small_double_click_ubuntu_deb_bootstraps_verified_release(self):
        for platform,arch in (("linux-x64","amd64"),("linux-arm64","arm64")):
            with self.subTest(platform=platform),tempfile.TemporaryDirectory() as td:
                folder=Path(td)
                src=self.make_archive(folder,"x64" if arch=="amd64" else "ARM64")
                prepared=prepare(src,mod.TAG,mod.REPO,chunk_size=12)
                installer=next(x for x in prepared if x.name.endswith("INSTALL.sh"))
                signature=mod.create_linux_launcher(installer,src,mod.TAG)
                deb,check=mod.create_deb(installer,platform,signature)
                self.assertTrue(deb.is_file())
                self.assertIn(arch,mod.sh("dpkg-deb","-f",deb,"Architecture"))
                self.assertTrue(check.is_file())
                content=mod.sh("dpkg-deb","-c",deb)
                self.assertIn("usr/bin/audiobookqc-preview",content)
                self.assertIn("usr/share/applications/audiobookqc-preview.desktop",content)
                self.assertIn(digest(deb),check.read_text())

    def test_refuses_unverified_preview_or_modified_source(self):
        expected=mod.RELEASE_SHA
        with patch.object(mod,"api") as api:
            api.return_value={"head_sha":"0"*40}
            with self.assertRaisesRegex(RuntimeError,"does not match"):
                mod.verify_preview("mac-intel")
        self.assertRegex(expected,r"^[0-9a-f]{40}$")

    def test_release_without_six_core_assets_is_blocked(self):
        with patch.object(mod,"api",return_value={
             "tag_name":mod.TAG,"target_commitish":mod.RELEASE_SHA,
             "draft":False,"prerelease":True,"assets":[]}):
            with self.assertRaisesRegex(RuntimeError,"Missing or corrupt core"):
                mod.verified_release()


if __name__=="__main__":
    unittest.main()
