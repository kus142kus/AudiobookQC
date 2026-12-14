"""Stable release version must be sourced from the installer, not stale beta jobs."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from scripts.verify_release_contract import check

ROOT = Path(__file__).resolve().parents[1]


class StableReleaseContractTests(unittest.TestCase):
    def make_fixture(self, directory):
        root=Path(directory)
        for name in ('scripts/build_installer.py','.github/workflows/build.yml',
                     '.github/workflows/publish-all-platforms.yml'):
            dest=root/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/name,dest)
        return root

    def test_exact_stable_source_version(self):
        self.assertEqual(check(), 'v2.0.0')

    def test_build_must_not_release_incomplete_windows_mac_only_package(self):
        with tempfile.TemporaryDirectory() as td:
            root=self.make_fixture(td)
            build=root/'.github/workflows/build.yml'
            with build.open('a', encoding='utf-8') as out:
                out.write("\n  release:\n    runs-on: ubuntu-latest\n")
            with self.assertRaisesRegex(ValueError, 'Core build must not contain'):
                check(root)

    def test_source_publisher_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            root=self.make_fixture(td)
            build=root/'.github/workflows/build.yml'
            build.write_text(build.read_text('utf-8').replace(
                'AQC_RELEASE_TAG: v2.0.0','AQC_RELEASE_TAG: v2.0.0-beta.15'),
                encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'must match'):
                check(root)

    def test_current_installer_needs_single_matching_publisher(self):
        with tempfile.TemporaryDirectory() as td:
            root=self.make_fixture(td)
            pub=root/'.github/workflows/publish-all-platforms.yml'
            pub.write_text(pub.read_text('utf-8').replace(
                'AQC_RELEASE_TAG: v2.0.0','AQC_RELEASE_TAG: v2.0.0-beta.15'),
                encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Canonical publisher'):
                check(root)

    def test_output_writes_the_stable_tag(self):
        with tempfile.TemporaryDirectory() as td:
            output=Path(td)/'output'
            env={**os.environ,'GITHUB_OUTPUT':str(output)}
            env.pop('AQC_RELEASE_TAG',None)
            result=subprocess.run([sys.executable,str(ROOT/'scripts/verify_release_contract.py'),
                                   '--github-output'],capture_output=True,text=True,env=env)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertEqual(output.read_text(encoding='utf-8'),'tag=v2.0.0\n')

    def test_release_contract_runs_before_model_download(self):
        build=(ROOT/'.github/workflows/build.yml').read_text('utf-8')
        self.assertLess(build.index('Validate release contract BEFORE installing large dependencies'),
                        build.index('Download and checksum BOTH models'))


if __name__ == '__main__':
    unittest.main()
