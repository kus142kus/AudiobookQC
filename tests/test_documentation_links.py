"""Stop outdated GitHub workflow URLs and missing docs from shipping again."""
from pathlib import Path
import tempfile
import unittest

from scripts import audit_documentation as docs


class DocumentationLinksTests(unittest.TestCase):
    def test_every_current_page_has_valid_local_and_workflow_links(self):
        self.assertEqual(docs.audit(), [])

    def test_missing_local_file_is_caught(self):
        with tempfile.TemporaryDirectory() as directory:
            page=Path(directory)/"index.md"
            page.write_text("# test",encoding="utf-8")
            self.assertIn("Missing internal target",docs.check_link(page,"missing.md",set()))

    def test_missing_website_anchor_is_caught(self):
        self.assertIn("Missing website anchor",
                      docs.check_link(docs.ROOT/"docs/index.html","#not-existing",{"downloads"}))

    def test_removed_beta_publisher_cannot_be_linked(self):
        actual="https://github.com/kus142kus/AudiobookQC/actions/workflows/publish-core.yml"
        self.assertIn("Workflow no longer exists",
                      docs.check_link(docs.ROOT/"README.md",actual,set()))

    def test_current_stable_publisher_exists(self):
        actual="https://github.com/kus142kus/AudiobookQC/actions/workflows/publish-all-platforms.yml"
        self.assertIsNone(docs.check_link(docs.ROOT/"README.md",actual,set()))


if __name__=="__main__":
    unittest.main()
