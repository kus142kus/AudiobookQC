"""Regression from father's REAL four-page 16_10 chapter Word report.

The actual report (03.12.2026) had 19 primary candidates:
14 Gabriel name spellings, 1 doubled б, 1 Цы/Ци spelling,
2 ambiguous ризницу/резницу vowels, only 1 semantically distinct
важность/важная. Plus 2 unconfirmed negation/word-segmentation artifacts.

Unit tests model the exact EXPORTED rows. They do NOT claim real audio
precision: speech files and independent human label ground truth unavailable.
"""
from pathlib import Path
import tempfile
import unittest

from docx import Document

from audiobook_qc.analysis import (
    effective_severity, high_impact_unconfirmed, low_value_difference,
    pronunciation_equivalence, asr_vowel_uncertainty,
    asr_consonant_uncertainty, fragile_negation_segmentation,
)
from audiobook_qc.report import generate_report


CHAPTER_PAIRS = [
    ('00:01:40', 'аббату', 'абату'),
    ('00:03:41', 'Габриель', 'Габриэль'),
    ('00:04:13', 'Габриель', 'Габриэль'),
    ('00:04:53', 'Габриель', 'Габриэль'),
    ('00:05:14', 'Габриель', 'Габриэль'),
    ('00:05:47', 'важность', 'важная'),
    ('00:06:04', 'Габриеля', 'Габриэля'),
    ('00:06:27', 'Габриель', 'Габриэль'),
    ('00:06:33', 'ризницу', 'резницу'),
    ('00:07:35', 'ризницу', 'резницу'),
    ('00:08:08', 'Габриель', 'Габриэль'),
    ('00:08:54', 'Габриель', 'Габриэль'),
    ('00:13:50', 'Габриель', 'Габриэль'),
    ('00:14:31', 'Габриель', 'Габриэль'),
    ('00:14:54', 'Габриеля', 'Габриэля'),
    ('00:15:32', 'Цыбуля', 'Цибуля'),
    ('00:15:36', 'Габриеля', 'Габриэля'),
    ('00:15:46', 'Габриель', 'Габриэль'),
    ('00:17:12', 'Габриель', 'Габриэль'),
]


def seconds(tc):
    h, m, s = (int(x) for x in tc.split(':'))
    return h * 3600 + m * 60 + s


def issue(index, timestamp, expected, spoken, *, confirmed=True):
    return {'id':str(index), 'kind':'replacement', 'severity':'high',
            'start':seconds(timestamp),'end':seconds(timestamp)+0.4,
            'spoken':spoken,'expected':expected,
            'dual_checked':True,'dual_confirmed':confirmed,'rechecked':True,
            'book_context':'Важный контекст из рукописи.'}


def cells(path,table=1):
    doc=Document(path)
    return [[c.text for c in r.cells] for r in doc.tables[table].rows[1:]]


class RealFatherReportRegression(unittest.TestCase):
    def test_exact_19_rows_classify_18_as_not_proven_voice_slips(self):
        items=[issue(i,ts,expected,spoken) for i,(ts,expected,spoken) in enumerate(CHAPTER_PAIRS)]
        self.assertEqual(len(items),19)
        self.assertEqual(sum(effective_severity(x)=='high' for x in items),1)
        self.assertEqual([(x['expected'],x['spoken']) for x in items if effective_severity(x)=='high'],
                         [('важность','важная')])
        self.assertEqual(sum(low_value_difference(x['spoken'],x['expected']) for x in items),15)
        self.assertEqual(sum(asr_vowel_uncertainty(x['spoken'],x['expected'])
                             and not low_value_difference(x['spoken'],x['expected'])
                             for x in items),2)

    def test_asr_name_and_spelling_variants_do_not_become_narrator_errors(self):
        pairs=[('Габриель','Габриэль'), ('Габриеля','Габриэля'),
               ('Габриелю','Габриэлю'), ('Габриелем','Габриэлем'),
               ('Цыбуля','Цибуля'),('Цыбули','Цибули')]
        for old,new in pairs:
            with self.subTest(old=old,new=new):
                self.assertTrue(pronunciation_equivalence(old,new))
                self.assertTrue(low_value_difference(old,new))
                self.assertEqual(effective_severity(issue(1,'00:00:10',old,new)),'review')

    def test_double_b_is_reviewable_not_a_certified_homophone(self):
        self.assertFalse(low_value_difference('аббату','абату'))
        self.assertTrue(asr_consonant_uncertainty('аббату','абату'))
        self.assertEqual(effective_severity(issue(1,'00:01:40','аббату','абату')),'review')

    def test_uncertain_church_vowel_can_still_be_in_optional_review(self):
        self.assertTrue(asr_vowel_uncertainty('ризницу','резницу'))
        self.assertFalse(low_value_difference('ризницу','резницу'))
        self.assertEqual(effective_severity(issue(1,'00:06:33','ризницу','резницу')),'review')

    def test_two_unconfirmed_false_negation_and_segmentation_alerts_not_in_short_word(self):
        examples=[
            issue(20,'00:05:35','Они','А не',confirmed=False),
            issue(21,'00:06:45','без чувств','безчусно',confirmed=False)]
        for x in examples:
            self.assertTrue(fragile_negation_segmentation(x['spoken'],x['expected']))
            self.assertFalse(high_impact_unconfirmed(x))

    def test_meaning_changes_and_real_negative_omissions_are_never_suppressed(self):
        for old,new in [('важность','важная'),('когда','как'),('войти','выйти'),
                        ('казнить','помиловать'),('не пришёл','пришёл'),
                        ('без денег','с деньгами'),('не буду','буду')]:
            with self.subTest(old=old,new=new):
                self.assertFalse(low_value_difference(old,new))
                self.assertFalse(asr_vowel_uncertainty(old,new))
                self.assertFalse(fragile_negation_segmentation(old,new))
        real=issue(25,'00:03:00','не приехал','приехал',confirmed=False)
        self.assertTrue(high_impact_unconfirmed(real))
        self.assertEqual(effective_severity(issue(2,'00:05:47','важность','важная')),'high')

    def test_short_word_contains_one_real_review_not_19_and_full_keeps_uncertain_vowels(self):
        items=[issue(i,ts,old,new) for i,(ts,old,new) in enumerate(CHAPTER_PAIRS)]
        items.extend([
            issue(20,'00:05:35','Они','А не',confirmed=False),
            issue(21,'00:06:45','без чувств','безчусно',confirmed=False)])
        project={'audio_name':'16_10.mp3','text_name':'16_10.docx',
                 'report_policy':'dual-gigaam','verification_mode':'thorough',
                 'duration':1200}
        with tempfile.TemporaryDirectory() as td:
            main=Path(td)/'Часть_001.docx'
            full=Path(td)/'Дополнительно.docx'
            generate_report(main,project,items,0,1200,scope='essential')
            generate_report(full,project,items,0,1200,scope='full')
            primary=cells(main,1)
            self.assertEqual(len(primary),1)
            self.assertIn('важность',primary[0][1])
            self.assertIn('важная',primary[0][2])
            main_text=' '.join(c.text for t in Document(main).tables
                               for r in t.rows for c in r.cells)
            self.assertNotIn('Габриэль',main_text)
            self.assertNotIn('абату',main_text)
            self.assertNotIn('Цибуля',main_text)
            self.assertNotIn('резницу',main_text)
            full_text=' '.join(c.text for t in Document(full).tables
                               for r in t.rows for c in r.cells)
            self.assertIn('резницу',full_text)
            self.assertIn('А не',full_text)
            self.assertIn('безчусно',full_text)


if __name__=='__main__':
    unittest.main()
