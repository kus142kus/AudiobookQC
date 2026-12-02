"""Regression tests for noisy 16_01 report and semantic-substitution safety.

These are deterministic tests of ranking and Word output, NOT listening tests
or proof of real ASR accuracy.
"""
import tempfile
import unittest
from pathlib import Path
from docx import Document

from audiobook_qc.analysis import (
    low_value_difference, close_inflection_candidate, chapter_heading_candidate,
    effective_severity,
)
from audiobook_qc.dual_engine import classify_independent
from audiobook_qc.report import generate_report


class PrecisionReportTests(unittest.TestCase):
    def issue(self, expected, spoken, **opts):
        data = dict(id=expected + spoken, kind='replacement',
                    severity='high', expected=expected, spoken=spoken,
                    start=80.0, end=81.0,
                    before_anchor='больше слез траура',
                    after_anchor='и смертей других',
                    dual_checked=True, rechecked=True, dual_confirmed=True)
        data.update(opts)
        return data

    def test_examples_from_real_report_do_not_hide_meaning_changes(self):
        # Obvious spoken-equivalent formatting should not consume ASR budget.
        self.assertTrue(low_value_difference('голубовато прозрачном',
                                             'голубовато-прозрачном'))
        self.assertTrue(low_value_difference('где либо', 'где-либо'))
        # Father's actual Nov 29 report contained several guaranteed
        # spelling/abbreviation artifacts, while 'как/когда' was an
        # actionable spoken replacement. Protect both sides of that tradeoff.
        for expected, spoken in [('св','Святой'),
                                 ('XIV','четырнадцатым'),
                                 ('ваз','вас')]:
            with self.subTest(expected=expected,spoken=spoken):
                self.assertTrue(low_value_difference(spoken,expected))
                self.assertEqual('review',effective_severity(self.issue(expected,spoken)))
        # Acoustically identical Russian homophones are NOT recorder errors
        # merely because ASR chose another spelling.
        for expected, spoken in [('кампания','компания'),
                                 ('примерять','примирять'),
                                 ('посветить','посвятить')]:
            with self.subTest(expected=expected,spoken=spoken):
                self.assertTrue(low_value_difference(spoken, expected))
                self.assertEqual('review', effective_severity(self.issue(expected,spoken)))
        # Similar inflection endings are still reviewable, not proven errors.
        for a,b in [('несчастий','несчастья'), ('несчастия','несчастья'),
                    ('страдание','страдания')]:
            with self.subTest(a=a,b=b):
                self.assertTrue(close_inflection_candidate(a,b))
                self.assertEqual('review', effective_severity(self.issue(a,b)))
        self.assertTrue(chapter_heading_candidate('Халерра Глава первая','ХОЛЕРА 1'))
        self.assertEqual('review', effective_severity(self.issue('ХОЛЕРА 1',
                                                                'Халерра Глава первая')))
        for a,b in [('городе','доме'), ('включить','выключить'),
                    ('войти','выйти'), ('купить','курить'),
                    ('положить','заложить'), ('как','когда'),
                    ('не пошел','пошел')]:
            with self.subTest(a=a,b=b):
                self.assertFalse(close_inflection_candidate(a,b))
                self.assertFalse(low_value_difference(a,b))
                self.assertEqual('high', effective_severity(self.issue(a,b)))

    def test_regenerated_word_preserves_review_but_hides_formal_noise(self):
        issues = [
            self.issue('несчастий','несчастья',start=104.,end=105.),
            self.issue('городе','доме',start=324.,end=325.),
            self.issue('голубовато-прозрачном','голубовато прозрачном',
                       start=59.,end=60.,dual_confirmed=False,
                       dual_checked=False,verification_skip='budget'),
        ]
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'review.docx'
            generate_report(out, {
                'audio_name':'16_01.mp3', 'text_name':'16_01.docx',
                'report_policy':'dual-gigaam', 'verification_mode':'fast',
            }, issues, 0, 1200)
            d = Document(str(out))
            all_text = ' '.join(c.text for t in d.tables for r in t.rows for c in r.cells)
            self.assertIn('городе',all_text)
            self.assertIn('несчастий',all_text)
            self.assertNotIn('голубовато-прозрачном',all_text)
            self.assertTrue(any('Это НЕ число ошибок диктора' in p.text
                                for p in d.paragraphs))

    def test_two_models_cannot_automatically_certify_soft_endings(self):
        issue=self.issue('несчастий','несчастья')
        out=classify_independent(issue,'больше слез траура несчастья и смертей других')
        self.assertTrue(out['dual_checked'])
        self.assertEqual('review', out['severity'])
        self.assertFalse(out['dual_confirmed'])
        important=self.issue('городе','доме')
        result=classify_independent(important,'в этом доме собрались люди')
        self.assertNotEqual('near_inflection', result.get('review_reason'))


if __name__ == '__main__':
    unittest.main()
