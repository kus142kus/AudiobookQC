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


    def test_one_missing_negation_at_part_joint_is_never_silent(self):
        # The 1-2 word rounding heuristic must not swallow a single 'не'.
        book = self.book[:170] + ['не'] + self.book[170:]
        issues, _, _ = compare(
            book, spoken(self.book[170:290], 1200),
            cursor=self.cursor, prev_tail_words=self.first[-50:],
            part_start=1200, part_end=2400, is_final_part=False)
        joint = [x for x in issues if x.get('boundary_edge') == 'part_joint']
        self.assertEqual(len(joint), 1, issues)
        self.assertEqual(joint[0]['expected'], 'не')
        self.assertEqual(joint[0]['start'], 1200)
        self.assertEqual(joint[0]['severity'], 'review')
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'negation.docx'
            generate_report(out, {
                'audio_name':'voice.mp3', 'text_name':'text.docx',
                'report_policy':'dual-gigaam'
            }, issues,1200,2400,scope='essential')
            body=' '.join(c.text for t in Document(out).tables
                          for r in t.rows for c in r.cells)
            self.assertIn('не',body)
            self.assertIn('00:20:00',body)

    def test_single_negation_at_whole_recording_start_and_end(self):
        # Noisy 1-2-word ordinary edges stay suppressed, yet an omitted
        # monosyllabic negation reverses meaning and requires listening.
        start_book=['не'] + self.book[:260]
        leading,_,_=compare(
            start_book,spoken(self.book[:180]),
            part_start=0,part_end=200,is_final_part=False)
        start_warnings=[x for x in leading
                        if x.get('boundary_edge')=='start']
        self.assertEqual(len(start_warnings),1,leading)
        self.assertEqual(start_warnings[0]['expected'],'не')

        end_book=self.book[:170]+['не']
        trailing,_,_=compare(
            end_book,spoken(self.book[40:170],200),
            cursor=40,part_start=200,part_end=400,is_final_part=True)
        end_warnings=[x for x in trailing
                      if x.get('boundary_edge')=='end']
        self.assertEqual(len(end_warnings),1,trailing)
        self.assertEqual(end_warnings[0]['expected'],'не')

    def test_long_boundary_gap_preserves_every_original_word_in_word(self):
        # A 70-word omitted paragraph at a 20-minute joint used to be
        # silently shortened to 38 words even in the optional full Word.
        missing = self.book[170:240]
        issues, _, _ = compare(
            self.book, spoken(self.book[240:365], 1200),
            cursor=self.cursor, prev_tail_words=self.first[-50:],
            part_start=1200, part_end=2400, is_final_part=False)
        candidates = [i for i in issues if i.get('boundary_edge') == 'part_joint']
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]['missing_word_count'], 70)
        self.assertEqual(candidates[0]['expected'], ' '.join(missing))
        with tempfile.TemporaryDirectory() as td:
            for scope in ('essential', 'full'):
                output = Path(td) / (scope + '.docx')
                generate_report(
                    output,
                    {'audio_name': 'book.mp3', 'text_name': 'book.docx',
                     'report_policy': 'dual-gigaam'},
                    issues, 1200, 2400, scope=scope)
                doc = Document(output)
                paragraphs = '\\n'.join(p.text for p in doc.paragraphs)
                self.assertIn('Полный текст длинных фрагментов', paragraphs)
                self.assertIn('ПО РУКОПИСИ: ' + ' '.join(missing), paragraphs)

    def test_beginning_and_ending_gaps_retain_full_manuscript_evidence(self):
        cases = [
            (0, spoken(self.book[60:160]), 'start', self.book[:60],
             0, 1200),
            (200, spoken(self.book[200:430], 1200), 'end',
             self.book[430:], 1200, 2400),
        ]
        for cursor, words, edge, missing, start, end in cases:
            with self.subTest(edge=edge):
                issues, _, _ = compare(
                    self.book, words, cursor=cursor, part_start=start,
                    part_end=end, is_final_part=(edge == 'end'))
                candidates = [i for i in issues if i.get('boundary_edge') == edge]
                self.assertEqual(len(candidates), 1)
                self.assertEqual(candidates[0]['expected'], ' '.join(missing))
                self.assertEqual(candidates[0]['missing_word_count'], len(missing))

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
