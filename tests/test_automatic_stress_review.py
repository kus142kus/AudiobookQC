"""Zero-cost, offline lexical-stress checks using the father's two input files.

These are timecoded listening prompts, never proof that the narrator placed
stress incorrectly. No third-party model/license/network required.
"""
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import wave

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))

from audiobook_qc.analysis import tokenize, normalize, low_value_difference
from audiobook_qc.linguistics import (
    glossary_lines, auto_accented_targets, acoustic_stress_candidates,
)
from audiobook_qc.report import generate_report
from docx import Document


def wav(path, amplitude=0.11, seconds=2):
    samples=[int(amplitude*32767*math.sin(2*math.pi*220*i/16000))
             for i in range(16000*seconds)]
    with wave.open(str(path),'wb') as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(struct.pack('<'+'h'*len(samples),*samples))


class StressReferenceTests(unittest.TestCase):
    def test_book_explicit_accent_does_not_split_word_or_create_false_slip(self):
        word='княги\u0301ня'
        self.assertEqual(tokenize(word),[word])
        self.assertEqual(normalize(word),'княгиня')
        self.assertTrue(low_value_difference(word,'княгиня'))
        manuscript='Говорила княги\u0301ня и все молчали.'
        self.assertEqual(len(tokenize(manuscript)),5)

    def test_accent_notation_parses_legacy_and_standard_plus_and_unicode(self):
        forms=glossary_lines('княги́ня\nкняги+ня\nкняг+иня\nли+са\nлиса́\n')
        self.assertEqual(forms['княгиня']['accent'],1)
        self.assertEqual(forms['лиса']['accent'],1)
        self.assertEqual(glossary_lines('ли+са')['лиса']['accent'],0)
        self.assertEqual(glossary_lines('Потёмкин')['потемкин']['accent'], 1)
        self.assertIsNone(glossary_lines('за́мёк')['замек']['accent'])

    def test_manuscript_yo_and_acute_are_auto_read_without_user_dictionary(self):
        entries=auto_accented_targets('Потёмкин открыл тяжёлую дверь. За́мок стоял. Москва ждала.')
        self.assertEqual(entries['потемкин']['accent'],1)
        self.assertEqual(entries['тяжелую']['accent'],1)
        self.assertEqual(entries['замок']['accent'],0)
        self.assertNotIn('москва',entries)

    def test_conflicting_contexts_are_never_mistaken_for_one_universal_stress(self):
        self.assertNotIn('замок',auto_accented_targets('За́мок открыт. Замо́к закрыт.'))

    def test_yo_e_conflict_and_unmarked_homograph_skip_universal_stress(self):
        self.assertNotIn('звезды',auto_accented_targets(
            'Я увидел звёзды. Звезды появились снова.'))
        self.assertNotIn('замок',auto_accented_targets(
            'За́мок разрушен. Другой замок сохранился.'))

    def test_only_real_sounding_manuscript_homographs_make_timed_review(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'audio.wav'
            wav(path)
            words=[{'word':'муки','start':.5,'end':.9},
                   {'word':'стоит','start':1.2,'end':1.6},
                   {'word':'выдумка','start':1.7,'end':1.95}]
            findings=acoustic_stress_candidates(
                path,0,0,2,words,{},manuscript='Его муки страшны. Он стоит.')
            self.assertEqual({i['spoken'] for i in findings},{'муки','стоит'})
            self.assertEqual(len({i['id'] for i in findings}),len(findings))
            self.assertTrue(all(i['severity']=='review' for i in findings))
            self.assertTrue(all(i['confidence']=='low' for i in findings))
            self.assertTrue(all('НЕ установила' in i['reason'] for i in findings))
            self.assertTrue(all(.5<=i['start']<1.6 for i in findings))
            self.assertFalse(any(i['spoken']=='выдумка' for i in findings))

    def test_no_phantom_stress_when_audio_is_silent(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'silence.wav'
            wav(path,amplitude=0.)
            self.assertEqual(acoustic_stress_candidates(
                path,0,0,2,[{'word':'замок','start':.2,'end':.7}],{},
                manuscript='Этот замок закрыт'),[])

    def test_overlap_timestamps_not_duplicated_in_next_chunk(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'audio.wav'
            wav(path)
            words=[{'word':'муки','start':.9,'end':1.2}]
            items=acoustic_stress_candidates(
                path,0,1.0,2,words,{},manuscript='Его муки',limit=10)
            self.assertEqual(items,[])

    def test_meaningful_yo_e_pair_keeps_timed_review_but_not_false_proof(self):
        from audiobook_qc.analysis import compare
        manuscript=('Когда наступил вечер, люди увидели, как все гости '
                    'вошли в комнату. После ужина всё оказалось готово, '
                    'и гости отправились домой спокойно и без спешки.')
        book=tokenize(manuscript)
        heard=['все' if token=='всё' else token for token in book]
        words=[{'word':word,'start':float(i)*.45,'end':float(i)*.45+.35}
               for i,word in enumerate(heard)]
        problems,_,_=compare(book,words,part_start=0,part_end=20,
                             total_duration=20,is_final_part=True)
        signals=[p for p in problems
                 if p.get('stress_signal')=='meaningful_yo_contrast']
        self.assertEqual(len(signals),1,problems)
        self.assertEqual(signals[0]['expected'],'всё')
        self.assertEqual(signals[0]['spoken'],'все')
        self.assertEqual(signals[0]['severity'],'review')
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'essential.docx'
            generate_report(out,{'audio_name':'voice.mp3','text_name':'text.docx',
                                 'report_policy':'dual-gigaam'},
                            problems,0,20,scope='essential')
            doc=Document(out)
            cells='\\n'.join(c.text for t in doc.tables
                           for row in t.rows for c in row.cells)
            paragraphs='\\n'.join(p.text for p in doc.paragraphs)
            self.assertIn('По рукописи: всё',cells)
            self.assertIn('Распознано: все',cells)
            self.assertIn('Не подтверждено',cells)
            self.assertIn('ЗВУК, УДАРЕНИЯ',paragraphs)

    def test_ordinary_yo_spelling_is_not_a_stress_false_alarm(self):
        from audiobook_qc.analysis import compare
        book=tokenize('Тяжёлая дверь открылась, а потом двери снова закрылись. '
                      'Так проходил ещё один обычный спокойный вечер.')
        heard=['Тяжелая' if token=='Тяжёлая' else
               'еще' if token=='ещё' else token for token in book]
        words=[{'word':word,'start':float(i),'end':float(i)+.3}
               for i,word in enumerate(heard)]
        problems,_,_=compare(book,words,part_start=0,part_end=30,
                             total_duration=30,is_final_part=True)
        self.assertFalse(any(i.get('stress_signal')=='meaningful_yo_contrast'
                             for i in problems))

    def test_only_three_tentative_stress_hints_in_part_word(self):
        issues=[{'id':f'stress-{i}', 'kind':'stress',
                 'stress_signal':'acoustic_energy_mismatch',
                 'start':10.0+i,'end':10.5+i,
                 'expected':'за́мок','spoken':'замок',
                 'severity':'review','reason':'Грубая акустическая гипотеза'}
                for i in range(10)]
        with tempfile.TemporaryDirectory() as td:
            short=Path(td)/'short.docx'
            full=Path(td)/'full.docx'
            project={'audio_name':'a.mp3','text_name':'b.docx',
                     'report_policy':'dual-gigaam'}
            generate_report(short,project,issues,0,60,scope='essential')
            generate_report(full,project,issues,0,60,scope='full')
            d1=Document(short)
            d2=Document(full)
            t1=' '.join(c.text for t in d1.tables for r in t.rows for c in r.cells)
            t2=' '.join(c.text for t in d2.tables for r in t.rows for c in r.cells)
            self.assertEqual(t1.count('По рукописи: за́мок'),3)
            self.assertEqual(t2.count('По рукописи: за́мок'),10)

    def test_stress_review_does_not_pollute_narrator_main_word(self):
        with tempfile.TemporaryDirectory() as td:
            audio=Path(td)/'audio.wav'
            wav(audio)
            issues=acoustic_stress_candidates(
                audio,0,0,2,[{'word':'мука','start':.5,'end':.9}],{},
                manuscript='У него была мука')
            self.assertEqual(len(issues),1)
            doc_meta={'audio_name':'audio.wav','text_name':'book.docx'}
            main=Path(td)/'main.docx'
            extra=Path(td)/'extra.docx'
            generate_report(main,doc_meta,issues,0,2,scope='essential')
            generate_report(extra,doc_meta,issues,0,2,scope='full')
            text_main=' '.join(c.text for t in Document(main).tables
                               for row in t.rows for c in row.cells)
            text_extra=' '.join(c.text for t in Document(extra).tables
                                for row in t.rows for c in row.cells)
            self.assertNotIn('му́ка',text_main)
            self.assertIn('му́ка',text_extra)


if __name__ == '__main__':
    unittest.main()
