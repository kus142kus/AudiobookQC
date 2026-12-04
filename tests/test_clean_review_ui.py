"""Review UI defaults: never present unverified ASR guesses as proved findings.

Smoke tests use mock project metadata; no user recordings or models required.
"""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from audiobook_qc.desktop_web import Bridge
from audiobook_qc.worker import count_high_priority


def candidate(cid, expected, spoken, *, confirmed=False, kind='replacement',
              severity='high', **kw):
    return {'id':cid, 'kind':kind, 'severity':severity,
            'spoken':spoken, 'expected':expected, 'start':20., 'end':21.,
            'dual_confirmed':confirmed, **kw}


class ReviewVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.items=[
            candidate('confirmed','городе','доме', confirmed=True),
            candidate('deferred','вошел','ушел', verification_skip='budget'),
            candidate('unconfirmed','войны','волны', dual_checked=True),
            candidate('ending','несчастий','несчастья', confirmed=True),
            candidate('formatted','где-либо','где либо', verification_skip='budget'),
            candidate('boundary','полная глава','—',kind='omission',
                      severity='review',boundary_candidate=True),
            candidate('acoustic','—','кашель',kind='sound_event',severity='review'),
            candidate('manual','написано','произнесено',kind='manual',severity='high'),
            candidate('allowed','городе','доме',confirmed=True,project_variant_allowed=True),
            candidate('rejected','городе','доме',confirmed=True),
        ]
        self.job={'id':'0123456789abcdef0123456789abcdef',
                  'audio_name':'16_01.mp3','text_name':'16_01.docx',
                  'report_policy':'dual-gigaam','duration':1200,
                  'parts':[{'index':1,'start':0,'end':1200,'status':'done'}],
                  'status':'completed'}

    def project(self,uncertain):
        bridge=Bridge.__new__(Bridge)
        with (patch('audiobook_qc.desktop_web.worker.load_job',return_value=self.job),
              patch('audiobook_qc.desktop_web.worker.all_issues',return_value=self.items),
              patch('audiobook_qc.desktop_web.worker.read_json',return_value={'rejected':'false'}),
              patch('audiobook_qc.desktop_web.worker.get_book_rules',return_value={'allowed':[]}),
              patch('audiobook_qc.desktop_web.worker.job_dir',return_value=Path(tempfile.gettempdir()))):
            return bridge.get_project(self.job['id'],uncertain)

    def test_normal_view_is_short_and_preserves_meaning_changes(self):
        result=self.project(False)
        ids={i['id'] for i in result['issues']}
        self.assertEqual(ids,{'confirmed','boundary','manual'})
        self.assertEqual(result['high_count'],2)
        self.assertEqual(result['all_count'],len(self.items))

    def test_genuine_alignment_outage_cannot_disappear_from_normal_ui(self):
        # A completed 100%-progress project may still have missing evidence.
        # Father's normal queue and status must show where audio/text matching
        # failed, without calling it a confirmed narrator mistake.
        self.items.append(candidate('unmatched','Речь не удалось сопоставить',
            'посторонняя расшифровка',kind='uncertain',severity='review',
            alignment_failure=True))
        project=self.project(False)
        ids={item['id'] for item in project['issues']}
        self.assertIn('unmatched',ids)
        self.assertEqual(project['alignment_incomplete'],1)
        self.assertEqual(project['high_count'],2)
        visible=next(x for x in project['issues'] if x['id']=='unmatched')
        self.assertTrue(visible['alignment_incomplete'])
        full=self.project(True)
        self.assertIn('unmatched',{x['id'] for x in full['issues']})

    def test_uncertain_negation_and_long_omission_are_visible_but_not_confirmed(self):
        self.items.extend([
            candidate('critical-negation','не приехал','приехал',
                      confirmed=False,kind='replacement',severity='review',
                      dual_checked=True),
            candidate('critical-omission','вместо этого герой открыл соседнюю дверь','—',
                      confirmed=False,kind='omission',severity='review',
                      dual_checked=True),
            candidate('unimportant','несчастий','несчастья',
                      confirmed=False,kind='replacement',severity='review',
                      dual_checked=True)
        ])
        result=self.project(False)
        ids={item['id'] for item in result['issues']}
        self.assertIn('critical-negation',ids)
        self.assertIn('critical-omission',ids)
        self.assertNotIn('unimportant',ids)
        for item in result['issues']:
            if item['id'] in ('critical-negation','critical-omission'):
                self.assertFalse(item['confirmed'])
        self.assertEqual(result['high_count'],2)

    def test_optional_full_view_keeps_unchecked_and_acoustics(self):
        result=self.project(True)
        ids={i['id'] for i in result['issues']}
        for item in ('deferred','unconfirmed','ending','formatted','acoustic','confirmed'):
            self.assertIn(item,ids)

    def test_true_clipping_is_separate_from_narrator_misreading(self):
        # A clipping waveform is a significant AUDIO defect, not proof of
        # misreading. It belongs in the short sound-review list while stress
        # guesses remain optional.
        self.items.extend([
            candidate('clipping-high','—','хрип',kind='clipping',
                      severity='high',confirmed=False),
            candidate('stress-high','замо́к','замок',kind='stress',
                      severity='high',confirmed=False),
        ])
        normal=self.project(False)
        detailed=self.project(True)
        self.assertIn('clipping-high',{x['id'] for x in normal['issues']})
        self.assertNotIn('stress-high',{x['id'] for x in normal['issues']})
        self.assertIn('clipping-high',{x['id'] for x in detailed['issues']})
        self.assertIn('stress-high',{x['id'] for x in detailed['issues']})
        self.assertEqual(normal['high_count'],2)

    def test_part_high_priority_count_matches_validated_severity(self):
        self.assertEqual(count_high_priority(self.items,'dual-gigaam'),3)
        # Raw part counters still include 'rejected' before the listener's
        # feedback; UI review-aware high_count excludes that entry. Allowed
        # book variants and near-inflections are not counted as high.

if __name__ == '__main__':
    unittest.main()
