"""Stable Debian packages verify the exact published shell installer and source."""
import io
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

from scripts.release_chunks import prepare, sidecar, verify_existing
from scripts.stable_linux_deb import make


class StableLinuxDebTests(unittest.TestCase):
    def make_source(self,folder,arch):
        src=Path(folder)/f"AudiobookQC-Linux-{arch}.tar.gz"
        with tarfile.open(src,"w:gz") as archive:
            payload=b"#!/bin/bash\nexit 0\n"
            item=tarfile.TarInfo("AudiobookQC/AudiobookQC")
            item.mode=0o755
            item.size=len(payload)
            archive.addfile(item,io.BytesIO(payload))
        sidecar(src)
        return src

    @unittest.skipUnless(shutil.which("dpkg-deb"),"dpkg-deb available only on Linux")
    def test_builds_arch_specific_installers_with_shas_and_stable_version(self):
        for arch,machine in (("x64","amd64"),("ARM64","arm64")):
            with self.subTest(arch=arch),tempfile.TemporaryDirectory() as td:
                source=self.make_source(td,arch)
                files=prepare(source,"v2.0.0","kus142kus/AudiobookQC",chunk_size=1024)
                manifest=Path(td)/"assets.txt"
                manifest.write_text("\n".join(map(str,files))+"\n",encoding="utf-8")
                package,checksum=make(source,"v2.0.0","kus142kus/AudiobookQC",manifest)
                self.assertIn(package.name,manifest.read_text("utf-8"))
                self.assertIn(checksum.name,manifest.read_text("utf-8"))
                verify_existing(package)
                machine_read=subprocess.check_output(
                    ["dpkg-deb","-f",str(package),"Architecture"],text=True).strip()
                version=subprocess.check_output(
                    ["dpkg-deb","-f",str(package),"Version"],text=True).strip()
                self.assertEqual(machine_read,machine)
                self.assertEqual(version,"2.0.0")
                entries=subprocess.check_output(["dpkg-deb","-c",str(package)],text=True)
                self.assertIn("usr/bin/audiobookqc",entries)
                self.assertIn("usr/share/applications/audiobookqc.desktop",entries)

    def test_stable_installer_does_not_accept_preview_name(self):
        with tempfile.TemporaryDirectory() as td:
            bogus=Path(td)/"AudiobookQC-Linux-x64-PREVIEW.tar.gz"
            bogus.touch()
            with self.assertRaisesRegex(ValueError,"stable Linux"):
                make(bogus,"v2.0.0","kus142kus/AudiobookQC",Path(td)/"assets.txt")


if __name__=="__main__":
    unittest.main()
