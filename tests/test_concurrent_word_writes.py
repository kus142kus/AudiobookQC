"""Real concurrent Word export regression for long audiobook projects.

A narrator may correct a finished 20-minute part while background recognition
creates or refreshes Word. Concurrent writers must never share a .pending.docx
file or leave a corrupt report. No speech models or audio fixtures are needed.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from docx import Document
from docx.document import Document as WordDocument
from audiobook_qc.report import generate_report


class AtomicReportSaveTests(unittest.TestCase):
    def test_two_simultaneous_word_exports_use_distinct_atomic_temp_files(self):
        started=threading.Barrier(2)
        paths=[]
        guard=threading.Lock()
        actual_save=WordDocument.save

        def delayed_save(doc, destination):
            with guard:
                paths.append(str(destination))
            # Force BOTH threads into save() together. The old code used
            # one fixed pending file and this scenario was a race.
            started.wait(timeout=15)
            return actual_save(doc, destination)

        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'Часть_001.docx'
            project={'audio_name':'голос.mp3','text_name':'книга.docx',
                     'report_policy':'dual-gigaam'}
            def make_report(i):
                issue={'id':f'human-{i}','kind':'manual','severity':'high',
                       'confidence':'human','human_confirmed':True,
                       'start':30+i,'end':30+i,'spoken':'произнесено',
                       'expected':f'Полный правильный вариант диктора {i}'}
                generate_report(out,project,[issue],0,1200,scope='essential')

            with patch.object(WordDocument,'save',delayed_save):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures=[pool.submit(make_report,i) for i in range(2)]
                    for task in futures:
                        task.result(timeout=30)
            self.assertEqual(len(paths),2)
            self.assertEqual(len(set(paths)),2,
                'Two exporters wrote the same temporary Word file')
            self.assertTrue(out.is_file())
            text=' '.join(c.text for t in Document(out).tables
                          for row in t.rows for c in row.cells)
            self.assertIn('Полный правильный вариант диктора',text)
            self.assertEqual(list(Path(td).glob('*.pending.docx')),[],
                             'Orphaned partial Word output left behind')


if __name__ == '__main__':
    unittest.main()
