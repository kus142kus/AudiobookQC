"""Stage A: deterministic contract tests (NOT real speech-recognition accuracy).

Tests use known transcripts and a stub independent model. They guarantee that
critical errors are not hidden by code and reports remain usable across restarts.
"""
from __future__ import annotations

import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from docx import Document

from audiobook_qc.analysis import (
    tokenize, compare, low_value_difference, effective_severity, attach_sentence_context,
)
from audiobook_qc.dual_engine import budget_for_mode, verify_with_gigaam
from audiobook_qc import worker
from audiobook_qc.book_rules import apply_book_rules
from audiobook_qc.report import generate_report
from audiobook_qc.desktop_web import Bridge


MANUSCRIPT = (
    'Сегодня наступило раннее утро за окном города и после этого великий герой '
    'увидел старинную книгу в старой библиотеке и решил открыть её в полной '
    'тишине перед длинной дорогой к далёкому светлому дому.'
)


def spoken(tokens, from_time=0):
    return [{'word':w,'start':from_time+i*.55,'end':from_time+i*.55+.45}
            for i,w in enumerate(tokens)]


class BoundaryAlignmentTests(unittest.TestCase):
    def test_missing_first_seven_words_is_visible_as_manual_candidate(self):
        words = tokenize(MANUSCRIPT)
        issues, _, _ = compare(words, spoken(words[7:]),part_start=0,
            part_end=30, total_duration=30,is_final_part=True)
        leading = [i for i in issues if i.get('boundary_edge')=='start']
        self.assertEqual(len(leading),1)
        self.assertEqual(leading[0]['missing_word_count'],7)
        self.assertEqual(leading[0]['kind'],'omission')
        self.assertNotEqual(leading[0]['severity'],'high')  # not proven silence

    def test_missing_last_seven_words_is_visible_as_manual_candidate(self):
        words=tokenize(MANUSCRIPT)
        issues, _, _=compare(words,spoken(words[:-7]),part_start=0,
            part_end=30,total_duration=30,is_final_part=True)
        suffix=[i for i in issues if i.get('boundary_edge')=='end']
        self.assertEqual(len(suffix),1)
        self.assertEqual(suffix[0]['missing_word_count'],7)

    def test_internal_omission_is_not_lost(self):
        words=tokenize(MANUSCRIPT)
        issues, _, _=compare(words,spoken(words[:10]+words[16:]),part_start=0,
            part_end=30,is_final_part=True)
        self.assertTrue(any(x['kind']=='omission' and not x.get('boundary_candidate') for x in issues))

    def test_no_fake_ending_for_intermediate_parts(self):
        words=tokenize(MANUSCRIPT)
        issues, _, _=compare(words,spoken(words[:-6],from_time=1200),cursor=0,
            part_start=1200,part_end=1800,is_final_part=False)
        self.assertFalse(any(x.get('boundary_candidate') for x in issues))

    def test_identical_manuscript_has_no_boundary_warning(self):
        words=tokenize(MANUSCRIPT)
        issues,_,_=compare(words,spoken(words),part_start=0,part_end=35,is_final_part=True)
        self.assertFalse(any(i.get('boundary_candidate') for i in issues))


class SemanticProtectionTests(unittest.TestCase):
    def test_not_masked_by_character_similarity(self):
        for book,said in [('включить','выключить'),('войти','выйти'),
                          ('купить','курить'),('положить','заложить'),
                          ('как','когда'),('нам','там'),('мир','тир'),
                          ('соединить','разъединить')]:
            with self.subTest(book=book,said=said):
                self.assertFalse(low_value_difference(book,said))
                self.assertEqual('high',effective_severity({'kind':'replacement',
                    'severity':'high','dual_confirmed':True,
                    'expected':book,'spoken':said}))

    def test_only_evidenced_equivalence_downgraded(self):
        for book,said in [('XIV','четырнадцатым'),('св','Святой'),('ваз','вас')]:
            with self.subTest(book=book):
                self.assertTrue(low_value_difference(book,said))
                self.assertEqual('review',effective_severity({'kind':'replacement',
                    'severity':'high','dual_confirmed':True,'expected':book,'spoken':said}))

    def test_original_sentence_is_attached(self):
        raw='Мама сказала: «Пора включить свет!» Потом все вышли.'
        item={'kind':'replacement','book_start_token':3,'expected':'включить','spoken':'выключить'}
        attach_sentence_context(raw,[item])
        self.assertIn('включить свет',item['book_context'])
        self.assertNotIn('Потом все',item['book_context'])


class DeepVerificationTests(unittest.TestCase):
    def candidates(self,n):
        return [{'id':f'issue-{i}', 'kind':'replacement','severity':'high',
                 'expected':'как','spoken':'когда',
                 'start':float(i*26+8),'end':float(i*26+9),
                 'before_anchor':'он сказал мне',
                 'after_anchor':'это было вчера'} for i in range(n)]

    def run_stub(self,n,budget,cached=None,callback=None):
        count=[]
        def decoder(model,clip):
            count.append(clip.name)
            return 'он сказал мне когда это было вчера'
        with tempfile.TemporaryDirectory() as td:
            out=verify_with_gigaam(object(),Path(td)/'book.mp3',self.candidates(n),
                n*26+120,lambda audio,start,length,dest:dest.write_bytes(b'wav'),
                decoder=decoder,budget=budget,cached=cached,on_result=callback)
        return out,len(count)

    def test_modes_are_distinct(self):
        self.assertEqual(budget_for_mode('fast'),28)
        self.assertEqual(budget_for_mode('thorough'),96)
        self.assertIsNone(budget_for_mode('maximum'))

    def test_fast_limits_and_marks_unchecked(self):
        out,calls=self.run_stub(40,budget_for_mode('fast'))
        self.assertEqual(calls,28)
        self.assertEqual(sum(i.get('verification_skip')=='budget' for i in out),12)
        self.assertEqual(sum(bool(i.get('dual_confirmed')) for i in out),28)

    def test_thorough_checks_more(self):
        out,calls=self.run_stub(102,budget_for_mode('thorough'))
        self.assertEqual(calls,96)
        self.assertEqual(sum(i.get('verification_skip')=='budget' for i in out),6)

    def test_maximum_checks_all_eligible(self):
        out,calls=self.run_stub(45,budget_for_mode('maximum'))
        self.assertEqual(calls,45)
        self.assertTrue(all(i.get('dual_checked') for i in out))
        self.assertFalse(any(i.get('verification_skip')=='budget' for i in out))

    def test_dense_candidates_share_one_short_audio_crop(self):
        many = self.candidates(5)
        for i,item in enumerate(many):
            item['start'] = 100+i*1.1
            item['end'] = item['start']+.5
        count=[]
        def decoder(model, clip):
            count.append(clip.name)
            return 'он сказал мне когда это было вчера'
        with tempfile.TemporaryDirectory() as td:
            out=verify_with_gigaam(object(),Path(td)/'book.mp3',many,400,
                lambda a,s,l,d:d.write_bytes(b'fake'),
                decoder=decoder,budget=None)
        self.assertEqual(len(count),1)
        self.assertTrue(all(i.get('dual_checked') for i in out))

    def test_resume_reuses_secondary_checkpoints(self):
        recorded={}
        out,calls=self.run_stub(5,budget_for_mode('maximum'),
                                callback=lambda x: recorded.update({x['id']:dict(x)}))
        self.assertEqual(calls,5)
        resumed,again=self.run_stub(5,budget_for_mode('maximum'),cached=recorded)
        self.assertEqual(again,0)
        self.assertEqual([x.get('dual_confirmed') for x in out],
                         [x.get('dual_confirmed') for x in resumed])


class BookMemoryAndWordTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.root_patch=patch.object(worker,'ROOT',self.root)
        self.root_patch.start()
        self.pid=uuid.uuid4().hex
        (self.root/'projects'/self.pid).mkdir(parents=True)
        self.issue={'id':'j1', 'kind':'replacement', 'severity':'high',
            'dual_confirmed':True, 'dual_checked':True, 'rechecked':True,
            'expected':'Лион','spoken':'Леон','start':120,'end':121,
            'book_context':'Герой вошёл в прекрасный город Лион.'}
        worker.save_job({'id':self.pid,'status':'completed','audio_name':'book.mp3',
            'text_name':'book.docx','duration':1200,'report_policy':'dual-gigaam',
            'verification_mode':'thorough',
            'parts':[{'index':1,'start':0,'end':1200,'status':'done'}]})
        worker.write_json(worker.job_dir(self.pid)/'parts'/'part-001.json',
            {'issues':[dict(self.issue)]})

    def tearDown(self):
        self.root_patch.stop()
        self.temp.cleanup()

    def test_unchecked_high_severity_never_crashes_counter(self):
        candidates = [
            {'kind':'replacement','severity':'high'},
            {'kind':'replacement','severity':'high','dual_confirmed':None},
            {'kind':'omission','severity':'high','dual_confirmed':False},
            {'kind':'replacement','severity':'high','dual_confirmed':True},
            {'kind':'sound_event','severity':'high','dual_confirmed':None},
            {'kind':'repeat','severity':'review'},
        ]
        self.assertEqual(worker.count_high_priority(candidates,'dual-gigaam'),2)
        self.assertEqual(worker.count_high_priority(candidates,'whisper-only'),5)

    def test_web_counters_handle_unverified_high_issue(self):
        unverified = dict(self.issue, id='unverified', dual_confirmed=None)
        absent = dict(self.issue, id='absent')
        absent.pop('dual_confirmed')
        worker.write_json(worker.job_dir(self.pid)/'parts'/'part-001.json',
            {'issues':[dict(self.issue),unverified,absent]})
        summary=Bridge().get_project(self.pid)
        self.assertEqual(summary['high_count'],1)
        self.assertEqual(summary['repeat_count'],0)

    def test_cached_first_part_completes_when_secondary_unconfirmed(self):
        """Regression: 20-minute chunks can reach Word and completion after recovery.

        No ASR model or real audio is used here.  The unconfirmed candidate
        deliberately has no dual_confirmed key, as in production.
        """
        job=worker.load_job(self.pid)
        job.update({'status':'error','processed_seconds':1200,'cursor':0,
                    'quality_mode':'extended-v1','model':'medium',
                    'audio_stored':'audio.mp3','text_stored':'text.docx'})
        job['parts'][0]['status']='working'
        worker.save_job(job)
        for idx in range(10):
            start=idx*120
            worker.write_json(worker.job_dir(self.pid)/'chunks'/f'p001_c{idx:03d}.json',
                {'start':start,'end':start+120,'words':[
                    {'word':'Сегодня','start':start+5.,'end':start+5.5}],
                 'acoustic':[]})
        mismatch={'id':'unchecked','kind':'replacement','severity':'high',
            'start':30.,'end':30.6,'spoken':'выключить',
            'expected':'включить','rechecked':False,
            'reason':'Требуется независимая перепроверка'}
        from audiobook_qc import dual_engine, events, linguistics
        with (patch.object(worker,'load_model',return_value=object()),
              patch.object(worker,'source_text',return_value=MANUSCRIPT),
              patch.object(worker,'compare',return_value=([mismatch],20,{'matched':1.0})),
              patch.object(dual_engine,'load_secondary_model',return_value=object()),
              patch.object(dual_engine,'verify_with_gigaam',side_effect=
                  lambda model,audio,issues,duration,cut_audio,**kwargs:issues),
              patch.object(events,'AudioEventDetector',return_value=object()),
              patch.object(linguistics,'annotate_term_issues',return_value=None)):
            worker.model_worker(self.pid)
        updated=worker.load_job(self.pid)
        self.assertEqual(updated['status'],'completed',updated.get('message'))
        self.assertEqual(updated['parts'][0]['status'],'done')
        self.assertEqual(updated['parts'][0]['high_count'],0)
        self.assertTrue((worker.job_dir(self.pid)/'reports'/'Часть_001.docx').exists())
        self.assertTrue((worker.job_dir(self.pid)/'reports'/'Полный_отчёт.docx').exists())

    def test_two_full_twenty_minute_parts_and_final_word_report(self):
        """Reproduce the original Mac failure window after part #1.

        Simulated ASR checkpoints avoid speech models, but the REAL worker
        creates both Word reports, increments the cursor, and completes the
        same 20+20-minute job without TypeError on unverified candidates.
        """
        job = worker.load_job(self.pid)
        job.update({'status':'error','duration':2400,'processed_seconds':1200,
                    'cursor':0,'quality_mode':'extended-v1','model':'medium',
                    'audio_stored':'audio.mp3','text_stored':'text.docx'})
        job['parts'] = [
            {'index':1,'start':0,'end':1200,'status':'working'},
            {'index':2,'start':1200,'end':2400,'status':'pending'},
        ]
        worker.save_job(job)
        for part in (1, 2):
            for idx in range(10):
                start=(part-1)*1200 + idx*120
                worker.write_json(worker.job_dir(self.pid)/'chunks'/
                    f'p{part:03d}_c{idx:03d}.json', {
                    'start':start,'end':start+120,'words':[{
                        'word':'Сегодня','start':start+5.,'end':start+5.5,
                    }],'acoustic':[],
                })
        unchecked={'id':'first_unverified','kind':'replacement',
                   'severity':'high','start':100.,'end':100.5,
                   'spoken':'вышел','expected':'вошёл'}
        verified={'id':'second_confirmed','kind':'replacement',
                  'severity':'high','dual_confirmed':True,
                  'dual_checked':True,'start':1300.,'end':1300.5,
                  'spoken':'закрыл','expected':'открыл'}
        observed=[]
        def fake_compare(doc, words, cursor, prev_tail, **kwargs):
            observed.append((cursor,len(prev_tail),kwargs['part_start']))
            if len(observed)==1:
                return [dict(unchecked)],20,{'matched':.95}
            return [dict(verified)],40,{'matched':.95}
        from audiobook_qc import dual_engine, events, linguistics
        with (patch.object(worker,'load_model',return_value=object()),
              patch.object(worker,'source_text',return_value=MANUSCRIPT),
              patch.object(worker,'compare',side_effect=fake_compare),
              patch.object(dual_engine,'load_secondary_model',return_value=object()),
              patch.object(dual_engine,'verify_with_gigaam',side_effect=
                  lambda model,audio,issues,duration,cut_audio,**kwargs:issues),
              patch.object(events,'AudioEventDetector',return_value=object()),
              patch.object(linguistics,'annotate_term_issues',return_value=None)):
            worker.model_worker(self.pid)
        updated=worker.load_job(self.pid)
        self.assertEqual(updated['status'],'completed',updated.get('message'))
        self.assertEqual(updated['cursor'],40)
        self.assertEqual(updated['processed_seconds'],2400)
        self.assertEqual([p['status'] for p in updated['parts']],['done','done'])
        self.assertEqual([p['high_count'] for p in updated['parts']],[0,1])
        self.assertEqual(observed,[(0,0,0),(20,10,1200)])
        for name in ('Часть_001.docx','Часть_002.docx','Полный_отчёт.docx'):
            report=worker.job_dir(self.pid)/'reports'/name
            self.assertTrue(report.is_file(),name)
            self.assertTrue(Document(report).paragraphs,name)

    def test_father_can_manually_save_entire_missed_paragraph_to_main_word(self):
        missing = ('Однажды путешественники встретились у старой пристани, '
                   'чтобы обсудить дальнейший путь, исправить путевые заметки '
                   'и убедиться, что ни одна важная подробность из дневника '
                   'не потерялась при подготовке окончательной аудиозаписи. '
                   'После долгого разговора каждый решил вернуться домой.')
        self.assertGreater(len(missing),250)
        item=worker.add_manual_finding(self.pid,120.4,'здесь фрагмент пропущен',missing)
        self.assertTrue(item['human_confirmed'])
        self.assertEqual(item['expected'],missing)
        path=worker.job_dir(self.pid)/'reports'/'Часть_001.docx'
        document=Document(path)
        paragraphs='\n'.join(p.text for p in document.paragraphs)
        self.assertIn('ПО РУКОПИСИ: '+missing,paragraphs)
        self.assertIn('00:02:00',paragraphs)
        with self.assertRaisesRegex(ValueError,'4000'):
            worker.add_manual_finding(self.pid,150,'слышно','и'*4001)

    def test_book_only_opt_in_and_clear(self):
        self.assertEqual(effective_severity(worker.all_issues(self.pid)[0]),'high')
        worker.remember_book_variant(self.pid,'j1')
        found=worker.all_issues(self.pid)
        self.assertTrue(found[0]['project_variant_allowed'])
        self.assertEqual(effective_severity(found[0]),'review')
        self.assertTrue(worker.get_book_rules(self.pid)['allowed'])
        other=apply_book_rules([self.issue],{'allowed':[]})
        self.assertEqual(effective_severity(other[0]),'high')
        worker.clear_book_variants(self.pid)
        self.assertEqual(effective_severity(worker.all_issues(self.pid)[0]),'high')

    def test_regenerated_word_shows_context(self):
        worker.refresh_reports(self.pid)
        document=Document(str(worker.job_dir(self.pid)/'reports'/'Часть_001.docx'))
        body=' '.join(c.text for t in document.tables for row in t.rows for c in row.cells)
        self.assertIn('Герой вошёл',body)
        self.assertIn('00:02:00',body)

    def test_draft_word_lists_unconfirmed_boundary(self):
        issue=dict(self.issue, id='edge', kind='omission', severity='review',
            boundary_candidate=True, expected='длинное окончание книги', spoken='—',
            dual_checked=False, dual_confirmed=False)
        path=self.root/'edge.docx'
        worker.refresh_reports(self.pid)
        job=worker.load_job(self.pid)
        generate_report(path,job,[issue],0,1200)
        d=Document(str(path))
        text=' '.join(p.text for p in d.paragraphs)
        self.assertIn('неподтверждённые участки',text.lower())
        cells=' '.join(c.text for t in d.tables for r in t.rows for c in r.cells)
        self.assertIn('длинное окончание',cells)

    def test_manual_not_promised_in_word_until_part_done(self):
        job=worker.load_job(self.pid)
        job['status']='paused';job['parts'][0]['status']='pending'
        worker.save_job(job)
        answer=Bridge().add_missed_error(self.pid,120,'неверно','верно')
        self.assertFalse(answer['word_updated'])
        self.assertEqual(len(worker.manual_issues(self.pid)),1)

    def test_book_variant_does_not_delete_raw_evidence(self):
        worker.remember_book_variant(self.pid,'j1')
        raw=worker.read_json(worker.job_dir(self.pid)/'parts'/'part-001.json')['issues']
        self.assertFalse(raw[0].get('project_variant_allowed',False))
        self.assertEqual(raw[0]['expected'],'Лион')


if __name__ == '__main__':
    unittest.main()
