"""Contract of the father's simple two-file → important-only Word workflow.

These tests exercise deterministic filtering and DOCX contents, not real
speech accuracy. Never label unverified candidates as proven narrator errors.
"""
from pathlib import Path
import sys
import tempfile
import unittest

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from audiobook_qc.report import generate_report
from audiobook_qc.dual_engine import omission_supported, classify_independent
from audiobook_qc.analysis import compare


def doc_text(path):
    doc=Document(path)
    return ('\n'.join(p.text for p in doc.paragraphs) + '\n' +
            '\n'.join(c.text for t in doc.tables for row in t.rows for c in row.cells))


class FinalEditorialContract(unittest.TestCase):
    def item(self, id, kind, expected, spoken, start, **updates):
        row={'id':id,'kind':kind,'start':start,'end':start+1,
             'severity':'high','rechecked':True,'dual_checked':True,
             'dual_confirmed':True,'expected':expected,'spoken':spoken,
             'reason':'Independent check only; verify on listening'}
        row.update(updates)
        return row

    def test_primary_word_is_short_and_detailed_word_preserves_evidence(self):
        findings=[
            self.item('true','replacement','городе','доме',324),
            self.item('manual','manual','как','когда',380,
                      dual_checked=False,dual_confirmed=False,rechecked=False),
            self.item('case','replacement','несчастий','несчастья',104),
            self.item('budget','replacement','Он не вернулся','Он вернулся',
                      580,dual_checked=False,dual_confirmed=False,
                      rechecked=False,verification_skip='budget'),
            self.item('failed','omission','возможно пропущенное предложение','—',900,
                      severity='review',dual_checked=False,dual_confirmed=False,
                      rechecked=False,verification_skip='error'),
            self.item('boundary','omission','потерянный целый абзац','—',1200,
                      severity='review',dual_checked=False,dual_confirmed=False,
                      rechecked=False,boundary_candidate=True),
            self.item('click','sound_event','—','—',744,
                      severity='review',dual_checked=False,dual_confirmed=False,
                      rechecked=False,reason='Спекулятивный щелчок'),
            self.item('stress','stress','лиса́','лиса',800,
                      severity='review',dual_checked=False,dual_confirmed=False,
                      rechecked=False,reason='Грубая оценка ударения'),
        ]
        project={'audio_name':'16_01.mp3','text_name':'16_01.docx',
                 'report_policy':'dual-gigaam','verification_mode':'thorough'}
        with tempfile.TemporaryDirectory() as d:
            concise=Path(d)/'Полный_отчёт.docx'
            extended=Path(d)/'Дополнительно'/'Полный_журнал.docx'
            generate_report(concise,project,findings,0,1200,scope='essential')
            generate_report(extended,project,findings,0,1200,scope='full')
            one=doc_text(concise)
            all_=doc_text(extended)
            for needed in ('городе','доме','00:05:24',
                           '00:06:20','потерянный целый абзац',
                           '00:20:00','Он не вернулся',
                           'возможно пропущенное предложение'):
                self.assertIn(needed,one)
            self.assertIn('ВАЖНЫЕ ЗАМЕЧАНИЯ ДЛЯ ИСПРАВЛЕНИЯ',one)
            for unneeded in ('несчастий','несчастья','Спекулятивный щелчок',
                             'Грубая оценка ударения'):
                self.assertNotIn(unneeded,one)
                self.assertIn(unneeded,all_)
            self.assertIn('Подробный журнал проверки озвучки',all_)
            self.assertIn('не являются установленным браком',all_)
            self.assertLess(len(one),len(all_))

    def test_unconfirmed_critical_negation_and_sentence_stay_in_short_word(self):
        # A skeptical second ASR must never lead to a FALSE "all clear" on
        # lost 'не' / a whole sentence. These remain unconfirmed LISTENING
        # tasks, not proven mistakes in the primary correction table.
        findings=[
            self.item('negative','replacement','не приехал','приехал',95,
                      dual_checked=True,dual_confirmed=False,severity='review'),
            self.item('sentence','omission','всё было намного сложнее чем казалось','—',
                      110,dual_checked=True,dual_confirmed=False,severity='review'),
            self.item('trivial','replacement','несчастья','несчастий',155,
                      dual_checked=True,dual_confirmed=False,severity='review'),
            self.item('ordinary','replacement','улица','дом',160,
                      dual_checked=True,dual_confirmed=False,severity='review'),
        ]
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'essential.docx'
            generate_report(out,{'audio_name':'speech.mp3','text_name':'book.docx',
                                'report_policy':'dual-gigaam'},findings,0,180,
                            scope='essential')
            content=doc_text(out)
            self.assertIn('не приехал',content)
            self.assertIn('всё было намного сложнее чем казалось',content)
            self.assertIn('00:01:35',content)
            self.assertIn('00:01:50',content)
            self.assertIn('неподтверждённые участки',content.lower())
            self.assertNotIn('несчастий',content)
            self.assertNotIn('улица',content)

    def test_still_preserves_original_including_manually_added_short_finding(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'essential.docx'
            issue=self.item('manual','manual','не','—',10,
                            dual_confirmed=False,rechecked=False,dual_checked=False)
            generate_report(path,{'audio_name':'a.mp3','text_name':'b.docx'},
                            [issue],0,20,scope='essential')
            text=doc_text(path)
            self.assertIn('00:00:10',text)
            self.assertIn('не',text)

    def test_long_omission_retains_exact_complete_correct_words_in_both_word_reports(self):
        # Father's purpose is to RE-RECORD the mistake. Previous Word renderer
        # truncated expected/spoken after 155 characters, losing the correction.
        full_expected = ('В тот вечер путешественники решили вернуться к старому '
                         'мосту, чтобы проверить, насколько далеко ушла вода, '
                         'и предупредить всех жителей, что дорога через реку '
                         'станет опасной после сильного ночного дождя.')
        full_heard = ('В тот вечер путешественники решили вернуться к старому '
                      'мосту и предупредить жителей о том, что дорога останется '
                      'открытой для всех после сильного ночного дождя.')
        self.assertGreater(len(full_expected), 155)
        self.assertGreater(len(full_heard), 155)
        problem = self.item('long-speech','replacement',full_expected,full_heard,183)
        project = {'audio_name':'озвучка.mp3','text_name':'книга.docx',
                   'report_policy':'dual-gigaam'}
        with tempfile.TemporaryDirectory() as d:
            for scope in ('essential','full'):
                path = Path(d)/(scope+'.docx')
                generate_report(path,project,[problem],0,600,scope=scope)
                doc=Document(path)
                cells=[cell.text for table in doc.tables
                       for row in table.rows for cell in row.cells]
                self.assertIn(full_expected,cells,
                              'Correct source words silently truncated from '+scope)
                self.assertIn(full_heard,cells,
                              'Recognized spoken words silently truncated from '+scope)
                self.assertIn('00:03:03',doc_text(path))

    def test_very_long_words_are_readable_in_table_and_complete_in_word_appendix(self):
        # The older layout clipped every correction at 155 chars; the first
        # preservation fix made pathological 5000-char strings spill out of
        # narrow table cells. Keep both readability and full source text.
        expected = ' '.join(['правильный_фрагмент'] * 25)
        spoken = ' '.join(['другой_фрагмент'] * 25)
        self.assertGreater(len(expected), 220)
        self.assertGreater(len(spoken), 220)
        issue = self.item('large-edit','replacement',expected,spoken,211)
        project = {'audio_name':'voice.mp3','text_name':'book.docx',
                   'report_policy':'dual-gigaam'}
        with tempfile.TemporaryDirectory() as d:
            for scope in ('essential','full'):
                path=Path(d)/(scope+'.docx')
                generate_report(path,project,[issue],0,600,scope=scope)
                doc=Document(path)
                cells=[cell.text for table in doc.tables
                       for row in table.rows for cell in row.cells]
                paragraph_text='\n'.join(p.text for p in doc.paragraphs)
                self.assertLess(max(map(len,cells)),230)
                self.assertIn('Полный текст длинных фрагментов',paragraph_text)
                self.assertIn('ПО РУКОПИСИ: '+expected,paragraph_text)
                self.assertIn('РАСПОЗНАНО: '+spoken,paragraph_text)
                self.assertIn('00:03:31',paragraph_text)

    def test_failed_alignment_is_prominent_in_short_word_instead_of_fake_all_clear(self):
        # The father must not receive a clean-looking short report when
        # Whisper found no speech or could not align it with the manuscript.
        cases=[
            compare(['рукопись']*60, [], part_start=1200, part_end=2400)[0][0],
            compare(['рукопись']*60,
                    [{'word':'посторонний','start':1201+i,'end':1201.5+i}
                     for i in range(25)],
                    part_start=1200,part_end=2400)[0][0],
        ]
        for n,item in enumerate(cases):
            with self.subTest(case=n),tempfile.TemporaryDirectory() as td:
                self.assertTrue(item.get('alignment_failure'))
                # Worker replaces empty-audio timecodes with the part limits.
                item=dict(item,start=1200.,end=2400.)
                path=Path(td)/'Часть_002.docx'
                generate_report(path,
                    {'audio_name':'голос.mp3','text_name':'книга.docx',
                     'report_policy':'dual-gigaam'},
                    [item],1200,2400,scope='essential')
                content=doc_text(path)
                self.assertIn('проверка неполная',content.lower())
                self.assertIn('НЕ означает, что ошибок нет',content)
                self.assertIn('00:20:00',content)
                self.assertIn(item['spoken'],content)
                self.assertIn('неподтверждённые участки',content.lower())

    def test_uncertain_52_word_gap_is_not_truncated_in_source_or_full_word(self):
        prefix=[f'начало{i}' for i in range(12)]
        missing=[f'пропущенный{i}' for i in range(52)]
        suffix=[f'конец{i}' for i in range(12)]
        book=prefix+missing+suffix
        heard=prefix+suffix
        words=[{'word':w,'start':float(i),'end':float(i)+.3}
               for i,w in enumerate(heard)]
        problems,_,alignment=compare(book,words,part_start=0,part_end=30,
                                     total_duration=30,is_final_part=True)
        huge=[i for i in problems if i.get('kind')=='uncertain' and
              i.get('expected','').startswith('пропущенный0 ')]
        self.assertEqual(len(huge),1,problems)
        self.assertEqual(huge[0]['expected'],' '.join(missing))
        self.assertIn('пропущенный51',huge[0]['expected'])
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'Полный_журнал.docx'
            generate_report(out,
                {'audio_name':'голос.mp3','text_name':'книга.docx',
                 'report_policy':'dual-gigaam'},
                problems,0,30,scope='full')
            text=doc_text(out)
            self.assertIn('пропущенный51',text)
            self.assertIn('ПО РУКОПИСИ: '+' '.join(missing),text)
            self.assertIn('Полный текст длинных фрагментов',text)
            # A whole missing paragraph is too consequential to disappear
            # from the father's short listening queue just because dual ASR
            # cannot establish a definite speaker mistake.
            short=Path(td)/'Часть_001.docx'
            generate_report(short,
                {'audio_name':'голос.mp3','text_name':'книга.docx',
                 'report_policy':'dual-gigaam'},
                problems,0,30,scope='essential')
            short_text=doc_text(short)
            self.assertIn('пропущенный51',short_text)
            self.assertIn('Полный текст длинных фрагментов',short_text)
            self.assertIn('неподтверждённые участки',short_text.lower())
            self.assertNotIn('Отобрано кандидатов: 1',short_text)

    def test_alignment_preserves_all_35_words_of_large_actionable_omission(self):
        # The old alignment kept only the first 30 tokens of a confirmed
        # 35-word omission. Word cannot repair a passage whose tail is missing.
        prefix=[f'начало{i}' for i in range(12)]
        missing=[f'пропуск{i}' for i in range(35)]
        suffix=[f'конец{i}' for i in range(12)]
        book=prefix+missing+suffix
        heard=prefix+suffix
        words=[{'word':w,'start':float(i),'end':float(i)+.25}
               for i,w in enumerate(heard)]
        problems,_,alignment=compare(book,words,part_start=0,part_end=30,
                                     total_duration=30,is_final_part=True)
        omissions=[x for x in problems if x.get('kind')=='omission']
        self.assertTrue(omissions,'The 35-word omission was not detected')
        self.assertEqual(omissions[0]['expected'],' '.join(missing))
        self.assertIn('пропуск34',omissions[0]['expected'])

    def test_short_lost_negation_gets_independent_verification(self):
        # A missing "не" is consequential even though it is one word.
        item=self.item('negation','omission','не','—',30,
                       before_anchor='он вчера внезапно',
                       after_anchor='вышел из дома')
        recognized='он вчера внезапно вышел из дома'
        self.assertTrue(omission_supported(item,recognized))
        verified=classify_independent(item,recognized)
        self.assertTrue(verified.get('dual_confirmed'),verified)
        self.assertEqual('high',verified['severity'])
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'essential.docx'
            generate_report(out,{'audio_name':'voice.mp3','text_name':'book.docx',
                                'report_policy':'dual-gigaam'},
                            [verified],0,90,scope='essential')
            word=doc_text(out)
            self.assertIn('00:00:30',word)
            self.assertIn('не',word)
            self.assertIn('Пропуск',word)

    def test_independent_omission_rejects_nonadjacent_anchors(self):
        item=self.item('bad','omission','важные слова автора','—',30,
                       before_anchor='он вчера внезапно',
                       after_anchor='вышел из дома')
        transcript='он вчера внезапно и после этого совершенно неожиданно поехал домой вышел из дома'
        self.assertFalse(omission_supported(item,transcript))
        self.assertFalse(classify_independent(item,transcript).get('dual_confirmed'))
        # Even one recognized word from the allegedly omitted phrase prevents
        # calling the ENTIRE phrase absent in father's primary report.
        partial='он вчера внезапно важные вышел из дома'
        self.assertFalse(omission_supported(item,partial))

    def test_no_false_full_omission_when_gigaam_heard_middle(self):
        issue=self.item('miss','omission','это важная пропущенная фраза','—',30,
                        before_anchor='в одной старой комнате',
                        after_anchor='он снова заплакал')
        plausible='в одной старой комнате это важная часть он снова заплакал'
        self.assertFalse(omission_supported(issue,plausible))
        self.assertFalse(classify_independent(issue,plausible).get('dual_confirmed'))
        self.assertTrue(omission_supported(issue,
                        'в одной старой комнате он снова заплакал'))

    def test_optional_full_word_never_truncates_many_unconfirmed_slips(self):
        # The old 'full' Word showed only 10 listening candidates even when
        # more were independently checked but not confirmed. They disappeared
        # from the document despite being needed to audit missed mistakes.
        findings = [
            self.item(f'unchecked-{n}','replacement',
                      f'правильно{n}', f'ошибка{n}', n*15,
                      severity='review', dual_checked=True,
                      dual_confirmed=False, rechecked=True)
            for n in range(1, 17)
        ]
        project = {'audio_name':'book.mp3','text_name':'book.docx',
                   'report_policy':'dual-gigaam'}
        with tempfile.TemporaryDirectory() as d:
            concise = Path(d)/'essential.docx'
            full = Path(d)/'full.docx'
            generate_report(concise, project, findings, 0, 900, scope='essential')
            generate_report(full, project, findings, 0, 900, scope='full')
            normal_text, full_text = doc_text(concise), doc_text(full)
            for n in range(1, 17):
                self.assertIn(f'правильно{n}', full_text)
                self.assertIn(f'ошибка{n}', full_text)
                self.assertNotIn(f'ошибка{n}', normal_text)
            self.assertNotIn('Ещё 6 кандидатов', full_text)
            self.assertIn('не установленные ошибки', full_text)

    def test_optional_full_word_keeps_all_stress_hints_only_as_hints(self):
        findings = [
            self.item(f'stress-{n}', 'stress', f'за́мок{n}', 'замок', n*9,
                      severity='review',dual_checked=False,
                      dual_confirmed=False,
                      reason=f'Подозрение на ударение {n}')
            for n in range(1, 42)
        ]
        project = {'audio_name':'book.mp3','text_name':'book.docx',
                   'report_policy':'dual-gigaam'}
        with tempfile.TemporaryDirectory() as d:
            concise = Path(d)/'essential.docx'
            full = Path(d)/'full.docx'
            generate_report(concise, project, findings, 0, 600, scope='essential')
            generate_report(full, project, findings, 0, 600, scope='full')
            normal_text, full_text = doc_text(concise), doc_text(full)
            self.assertNotIn('Подозрение на ударение 41', normal_text)
            self.assertIn('Подозрение на ударение 41', full_text)
            self.assertIn('не являются установленным браком', full_text)
            self.assertNotIn('Остальные 6 предположений', full_text)

    def test_optional_full_word_includes_uncertain_alignment_and_respects_rejection(self):
        unknown = self.item('lost', 'uncertain', 'Нужна ручная сверка рукописи',
                            'неразборчивое место', 93,
                            severity='review',dual_checked=False,
                            dual_confirmed=False)
        rejected = self.item('rejected','replacement','пример','УНИКАЛЬНАЯ_ОШИБКА_ДЛЯ_ТЕСТА',113)
        project = {'audio_name':'a.mp3','text_name':'b.docx',
                   'report_policy':'dual-gigaam'}
        with tempfile.TemporaryDirectory() as d:
            concise = Path(d)/'concise.docx'
            full = Path(d)/'full.docx'
            generate_report(concise, project, [unknown,rejected],0,200,
                            reviews={'rejected':'false'},scope='essential')
            generate_report(full, project, [unknown,rejected],0,200,
                            reviews={'rejected':'false'},scope='full')
            self.assertNotIn('неразборчивое место',doc_text(concise))
            self.assertIn('неразборчивое место',doc_text(full))
            self.assertNotIn('УНИКАЛЬНАЯ_ОШИБКА_ДЛЯ_ТЕСТА', doc_text(full))

    def test_unknown_scope_is_not_silently_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                generate_report(Path(d)/'x.docx',
                                {'audio_name':'a','text_name':'b'},[],
                                0,1,scope='silent_drop_all')


if __name__ == '__main__':
    unittest.main()
