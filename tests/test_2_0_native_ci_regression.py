"""Fast regressions for the source-test errors that blocked all 2.0 binaries.

No external ASR downloads, numpy or Apple hardware are required.
"""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))

from audiobook_qc.dual_engine import verify_with_gigaam
from audiobook_qc.report import generate_report
from docx import Document


class NativeBuildQualityRegression(unittest.TestCase):
    def test_failed_secondary_recognizer_cannot_leave_false_confirmations(self):
        issue={'id':'same','kind':'replacement',
               'expected':'городе','spoken':'доме',
               'severity':'high','dual_confirmed':True,
               'dual_checked':True,'start':42.0,'end':43.0}
        def fail(*args):
            raise RuntimeError('independent ASR unavailable')
        with tempfile.TemporaryDirectory() as td:
            out=verify_with_gigaam(object(),Path(td)/'book.wav',
                [issue],1000,fail)
        self.assertEqual(out[0]['severity'],'review')
        self.assertIs(out[0].get('dual_confirmed'),False)
        self.assertIs(out[0].get('dual_checked'),False)
        self.assertEqual(out[0].get('verification_skip'),'error')

    def test_both_real_export_scopes_have_readable_heading_and_header(self):
        job={'audio_name':'book.wav','text_name':'book.docx',
             'report_policy':'dual-gigaam'}
        for scope,label in (('essential','ВАЖНЫЕ ЗАМЕЧАНИЯ ДЛЯ ИСПРАВЛЕНИЯ'),
                            ('full','Подробный журнал проверки озвучки')):
            with self.subTest(scope=scope), tempfile.TemporaryDirectory() as d:
                target=Path(d)/'word.docx'
                generate_report(target,job,[],0,1200,scope=scope)
                report=Document(target)
                self.assertTrue(report.sections[0].header.paragraphs)
                self.assertTrue(report.sections[0].footer.paragraphs)
                self.assertTrue(any(label in p.text for p in report.paragraphs))


if __name__ == '__main__':
    unittest.main()
