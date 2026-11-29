"""Regression tests: manuscript gaps at 20-minute joints and Word visibility.

Pure alignment tests do not establish the accuracy of neural transcription.
"""
import tempfile
import unittest
from pathlib import Path
from docx import Document
from audiobook_qc.analysis import compare
from audiobook_qc.report import generate_report


def spoken(tokens, start=0):
    return [{"word": word, "start": start + i * .55, "end": start + i * .55 + .45}
            for i, word in enumerate(tokens)]


class IntermediateJointTests(unittest.TestCase):
    def setUp(self):
        self.book = [f"слово{i:05d}" for i in range(500)]
        self.first = spoken(self.book[30:170])
        issues, self.cursor, _ = compare(
            self.book, self.first, cursor=30,
            part_start=0, part_end=1200, is_final_part=False)
        self.assertEqual(self.cursor, 170)
        self.assertFalse(any(i.get("boundary_edge") == "part_joint" for i in issues))

    def test_missing_words_at_joint(self):
        for count in (3, 7, 12, 25):
            with self.subTest(count=count):
                issues, _, _ = compare(
                    self.book, spoken(self.book[170+count:295], 1200),
                    cursor=self.cursor, prev_tail_words=self.first[-50:],
                    part_start=1200, part_end=2400, is_final_part=False)
                joint = [i for i in issues if i.get("boundary_edge") == "part_joint"]
                self.assertEqual(len(joint), 1)
                self.assertEqual(joint[0]["kind"], "omission")
                self.assertEqual(joint[0]["severity"], "review")
                self.assertEqual(joint[0]["missing_word_count"], count)

    def test_contiguous_parts_do_not_warn(self):
        issues, _, _ = compare(
            self.book, spoken(self.book[170:290], 1200),
            cursor=self.cursor, prev_tail_words=self.first[-50:],
            part_start=1200, part_end=2400, is_final_part=False)
        self.assertFalse(any(i.get("boundary_edge") == "part_joint" for i in issues))

    def test_one_or_two_word_rounding_does_not_warn(self):
        for count in (1, 2):
            with self.subTest(count=count):
                issues, _, _ = compare(
                    self.book, spoken(self.book[170+count:290], 1200),
                    cursor=self.cursor, prev_tail_words=self.first[-50:],
                    part_start=1200, part_end=2400, is_final_part=False)
                self.assertFalse(any(i.get("boundary_edge") == "part_joint" for i in issues))

    def test_no_prior_evidence_no_warning(self):
        issues, _, _ = compare(
            self.book, spoken(self.book[195:290], 1200),
            cursor=self.cursor, prev_tail_words=[],
            part_start=1200, part_end=2400, is_final_part=False)
        self.assertFalse(any(i.get("boundary_edge") == "part_joint" for i in issues))

    def test_warning_is_in_word_report(self):
        issues, _, _ = compare(
            self.book, spoken(self.book[182:300], 1200),
            cursor=self.cursor, prev_tail_words=self.first[-50:],
            part_start=1200, part_end=2400, is_final_part=False)
        self.assertTrue(any(i.get("boundary_edge") == "part_joint" for i in issues))
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "part-002.docx"
            generate_report(out, {
                "audio_name": "book.mp3", "text_name": "book.docx",
                "report_policy": "dual-gigaam", "verification_mode": "thorough",
            }, issues, 1200, 2400)
            doc = Document(str(out))
            txt = " ".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
            self.assertIn("слово00170", txt)
            self.assertIn("слово00181", txt)
            self.assertIn("00:20:00", txt)

    def test_many_unverified_items_cannot_hide_boundary_warning(self):
        issues = [{
            "id": f"pending-{i}", "kind": "replacement", "severity": "review",
            "confidence": "low", "start": 100+i, "end": 101+i,
            "expected": "правильно", "spoken": "иначе", "verification_skip": "budget"
        } for i in range(13)]
        issues.append({
            "id": "joint-warning", "kind": "omission", "severity": "review",
            "confidence": "low", "start": 1200., "end": 1200.,
            "expected": "слова на стыке частей", "spoken": "—",
            "boundary_candidate": True, "boundary_edge": "part_joint"
        })
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "report.docx"
            generate_report(out, {"audio_name":"book.mp3", "text_name":"book.docx",
                                  "report_policy":"dual-gigaam"}, issues, 0, 2400)
            doc = Document(str(out))
            txt = " ".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
            self.assertIn("слова на стыке частей", txt)


if __name__ == "__main__":
    unittest.main()
