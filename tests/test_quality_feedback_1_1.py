"""User-audited audiobook evidence and missed-error workflow regressions.

These are deterministic code tests. They do NOT estimate model recall or replace
blind human listening tests on real recordings.
"""
from __future__ import annotations

import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from docx import Document

from audiobook_qc.analysis import (
    effective_severity, low_value_difference, pronunciation_equivalence,
)
from audiobook_qc.dual_engine import verify_with_gigaam
from audiobook_qc import worker


class PronunciationNoiseTests(unittest.TestCase):
    def issue(self, expected, spoken):
        return {'kind': 'replacement', 'severity': 'high', 'dual_confirmed': True,
                'expected': expected, 'spoken': spoken}

    def test_saint_abbreviation_from_papa_report(self):
        self.assertIn('сокращени', pronunciation_equivalence('Святой', 'св'))
        self.assertTrue(low_value_difference('Святой', 'св'))
        self.assertEqual('review', effective_severity(self.issue('св', 'Святой')))

    def test_roman_ordinal_from_papa_report(self):
        self.assertTrue(low_value_difference('четырнадцатым', 'XIV'))
        self.assertEqual('review', effective_severity(self.issue('XIV', 'четырнадцатым')))
        # Do not silently hide arbitrary numerals / materially different numbers.
        self.assertFalse(low_value_difference('пятнадцатым', 'XIV'))

    def test_final_devoicing_from_papa_report(self):
        self.assertTrue(low_value_difference('вас', 'ваз'))
        self.assertEqual('review', effective_severity(self.issue('ваз', 'вас')))
        self.assertFalse(low_value_difference('вас', 'ВАЗ'))  # protect all-caps names

    def test_real_semantic_mistake_must_survive(self):
        self.assertFalse(low_value_difference('когда', 'как'))
        self.assertEqual('high', effective_severity(self.issue('как', 'когда')))
        self.assertFalse(low_value_difference('без', 'бес'))  # negations are protected

    def test_proper_names_stay_reviewable(self):
        # Pronunciation of these names genuinely depends on the text and voice;
        # do not silently learn to suppress all "Лион/Леон" occurrences.
        self.assertFalse(low_value_difference('Леон', 'Лион'))

    def test_independent_budget_skips_three_low_value_examples(self):
        issues = []
        for i, (src, rec) in enumerate((('св','Святой'), ('XIV','четырнадцатым'),
                                        ('как','когда'), ('ваз','вас'))):
            issues.append({'id':str(i), 'kind':'replacement', 'severity':'review',
                           'expected':src,'spoken':rec,'start':float(i*10+12),
                           'end':float(i*10+13),
                           'before_anchor':'он увидел что это',
                           'after_anchor':'его большой дом'})
        calls = []
        def decoder(model, clip):
            calls.append(clip.name)
            return 'он увидел что это когда его большой дом'
        with tempfile.TemporaryDirectory() as d:
            out = verify_with_gigaam(object(),Path(d)/'audio.wav', issues, 180,
                lambda file,start,length,target:target.write_bytes(b'fake'),
                decoder=decoder,budget=2)
        self.assertEqual(1, len(calls))
        self.assertTrue(out[2].get('dual_confirmed'))
        self.assertFalse(out[0].get('dual_confirmed',False))


class ManualFindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.temp = Path(self.tmp.name)
        self.pid = uuid.uuid4().hex
        (self.temp / 'projects' / self.pid).mkdir(parents=True)
        self.fake_root = patch.object(worker, 'ROOT', self.temp)
        self.fake_root.start()
        self.job = {'id':self.pid, 'status':'completed', 'audio_name':'book.mp3',
            'text_name':'book.docx','duration':2400,'report_policy':'dual-gigaam',
            'parts':[{'index':1,'start':0,'end':1200,'status':'done'},
                     {'index':2,'start':1200,'end':2400,'status':'done'}]}
        worker.save_job(self.job)
        for n in (1,2):
            worker.write_json(worker.job_dir(self.pid)/'parts'/f'part-{n:03d}.json',{'issues':[]})

    def tearDown(self):
        self.fake_root.stop()
        self.tmp.cleanup()

    def test_missed_error_saved_and_appears_in_part_and_full_word(self):
        x=worker.add_manual_finding(self.pid, 1637, 'когда', 'как')
        self.assertEqual('manual',x['kind'])
        self.assertTrue(x.get('human_confirmed'))
        self.assertEqual(1,len(worker.manual_issues(self.pid)))
        self.assertEqual(1,len(worker.all_issues(self.pid)))
        part2=worker.job_dir(self.pid)/'reports'/'Часть_002.docx'
        final=worker.job_dir(self.pid)/'reports'/'Полный_отчёт.docx'
        part1=worker.job_dir(self.pid)/'reports'/'Часть_001.docx'
        for file in (part1,part2,final):
            self.assertTrue(file.is_file(),file)
        def content(file):
            d=Document(file)
            return ' '.join(c.text for t in d.tables for r in t.rows for c in r.cells)
        self.assertNotIn('когда',content(part1))
        for file in (part2,final):
            self.assertIn('когда',content(file))
            self.assertIn('как',content(file))
            self.assertIn('00:27:17',content(file))
        # Repeated submissions do not duplicate the listener note.
        self.assertEqual(x['id'],worker.add_manual_finding(self.pid,1637,'когда','как')['id'])
        self.assertEqual(1,len(worker.manual_issues(self.pid)))

    def test_rebuild_old_report_without_rerunning_whisper(self):
        # Stored independent confirmations from an older app must not force
        # orthographic noise into a report after the rules are upgraded.
        cases=[('св','Святой',1422), ('XIV','четырнадцатым',1607),
               ('как','когда',1637), ('Лион','Леон',1930),
               ('ваз','вас',2177)]
        issues=[]
        for n,(expected,spoken,time) in enumerate(cases):
            issues.append({'id':str(n),'kind':'replacement','severity':'high',
                           'dual_confirmed':True,'dual_checked':True,'rechecked':True,
                           'start':time,'end':time+.25,'spoken':spoken,'expected':expected})
        worker.write_json(worker.job_dir(self.pid)/'parts'/'part-002.json',{'issues':issues})
        worker.refresh_reports(self.pid)
        path=worker.job_dir(self.pid)/'reports'/'Часть_002.docx'
        d=Document(path)
        content=' '.join(c.text for t in d.tables for r in t.rows for c in r.cells)
        self.assertIn('когда',content)
        self.assertIn('Лион',content)  # Do not silently hide uncertain names.
        self.assertNotIn('Святой',content)
        self.assertNotIn('четырнадцатым',content)
        self.assertNotIn('ваз',content)
        self.assertEqual('completed',worker.load_job(self.pid)['status'])
        self.assertEqual(5,len(worker.read_json(worker.job_dir(self.pid)/'parts'/'part-002.json')['issues']))

    def test_reject_invalid_entries(self):
        for time in (-1, float('nan'), 2500, 'not a time'):
            with self.assertRaises(ValueError):
                worker.add_manual_finding(self.pid,time,'когда','как')
        with self.assertRaises(ValueError):
            worker.add_manual_finding(self.pid,1637,'','как')
        self.assertFalse((worker.job_dir(self.pid)/'manual_findings.json').exists())


if __name__ == '__main__':
    unittest.main()
