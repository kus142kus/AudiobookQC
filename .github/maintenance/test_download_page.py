"""Protect the public download page from circular links and stale release names."""
from pathlib import Path
import re
import unittest

ROOT=Path(__file__).resolve().parents[2]
PAGE=(ROOT/"docs/index.html").read_text(encoding="utf-8")
README=(ROOT/"README.md").read_text(encoding="utf-8")


class PublicDownloadsTests(unittest.TestCase):
    def test_brand_is_not_self_referring_button(self):
        self.assertIn('<span class="logo" aria-label="AudiobookQC">', PAGE)
        self.assertNotIn('<a class="logo" href="./">', PAGE)

    def test_all_version_statuses_match_single_public_release(self):
        self.assertIn('const core=available.find(coreReady)||null;', PAGE)
        self.assertNotIn('const expectedTag=', PAGE)
        self.assertNotIn('const previousTag=', PAGE)
        self.assertNotIn("Beta 1", PAGE)
        self.assertIn("версия уточняется", PAGE)
        self.assertIn("Проверенный комплект пока недоступен", PAGE)

    def test_readme_has_direct_release_link_not_duplicate_page_button(self):
        self.assertNotIn("Открыть страницу загрузки", README)
        self.assertIn("https://github.com/kus142kus/AudiobookQC/releases",
                      README)
        self.assertNotIn("releases/tag/v2.0.0-beta.9",README)
        self.assertIn("https://kus142kus.github.io/AudiobookQC/#downloads", README)


if __name__=="__main__":
    unittest.main()
