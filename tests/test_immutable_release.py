"""No-network regression checks for immutable release tags and Linux split."""
import io
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from scripts import release_chunks
from scripts.build_installer import selected_release_tag


class ReleaseChunkTests(unittest.TestCase):
    def test_release_tag_uses_unique_ci_value_and_validates_input(self):
        with patch.dict(os.environ, {'AQC_RELEASE_TAG':'v1.1.0-rc.' + 'a'*40}):
            self.assertEqual(selected_release_tag(), 'v1.1.0-rc.' + 'a'*40)
        with patch.dict(os.environ, {'AQC_RELEASE_TAG':'../bad!'}):
            with self.assertRaises(ValueError):
                selected_release_tag()

    def test_verified_parts_reconstruct_original_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            bundle=root/'AudiobookQC-Linux-x64-PREVIEW.tar.gz'
            with tarfile.open(bundle, 'w:gz') as tar:
                info=tarfile.TarInfo('AudiobookQC/AudiobookQC')
                data=bytes(range(256)) * 10
                info.mode=0o755
                info.size=len(data)
                tar.addfile(info, io.BytesIO(data))
            release_chunks.sidecar(bundle)
            assets=release_chunks.prepare(bundle,'v1.1.0-rc.'+'a'*40,
                                           'kus142kus/AudiobookQC',chunk_size=160)
            parts=sorted((p for p in assets if '.part' in p.name
                          and not p.name.endswith('.sha256')), key=lambda p:p.name)
            self.assertGreaterEqual(len(parts), 2)
            self.assertEqual(b''.join(p.read_bytes() for p in parts),bundle.read_bytes())
            self.assertTrue(all(release_chunks.digest(p)==
                                p.with_name(p.name+'.sha256').read_text().split()[0]
                                for p in parts))
            helper=[p for p in assets if p.name.endswith('-INSTALL.sh')]
            self.assertEqual(len(helper),1)
            text=helper[0].read_text()
            self.assertIn('sha256sum -c --status',text)
            self.assertIn('curl --fail',text)
            self.assertIn('AudiobookQC installed',text)

    def test_tampered_source_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            bundle=root/'AudiobookQC-Linux-ARM64-PREVIEW.tar.gz'
            bundle.write_bytes(b'fake content')
            release_chunks.sidecar(bundle)
            bundle.write_bytes(b'tampered')
            with self.assertRaises(ValueError):
                release_chunks.prepare(bundle,'v1.1.0-rc.abcdef','kus142kus/AudiobookQC',
                                       chunk_size=160)


if __name__ == '__main__':
    unittest.main()
