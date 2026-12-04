"""Father's public acceptance contract: useful findings, no technical interface."""
import tempfile
import unittest
from pathlib import Path
from docx import Document
from audiobook_qc.sound_review import select_actionable_sounds
from audiobook_qc.report import generate_report


def event(kind, seconds, **kw):
    return {'id':f'{kind}-{seconds}', 'kind':kind, 'start':float(seconds),
            'end':float(seconds)+.5, 'reason':'Возможный звуковой дефект.',
            'spoken':'—', 'expected':'—', 'severity':'review', **kw}


class SoundSelectionTests(unittest.TestCase):
    def test_strong_outside_noise_retained_without_weak_guess_flood(self):
        issues=[event('sound_event',i,score=.78,subtype='cough')
                for i in range(0,1200,4)]
        issues += [event('sound_event',325,score=.97,subtype='knock'),
                   event('sound_event',326,score=.96,subtype='knock'),
                   event('clipping',600, severity='high')]
        selected=select_actionable_sounds(issues,start=0,end=1200)
        self.assertEqual([(i['kind'],i['start']) for i in selected],
                         [('sound_event',325.0), ('clipping',600.0)])

    def test_persistent_hum_not_one_vowel(self):
        i=[event('hum',12),event('hum',145),event('hum',264),
           event('hiss',340)]
        chosen=select_actionable_sounds(i,start=0,end=300)
        self.assertEqual([(x['kind'],x['start']) for x in chosen],[('hum',12.0)])

    def test_main_word_includes_strong_noise_and_reading_but_not_weak_events(self):
        issues=[event('sound_event',10,score=.7,subtype='knock'),
                event('sound_event',25,score=.98,subtype='knock'),
                dict(event('replacement',100),severity='high',
                     expected='не пришёл',spoken='пришёл',
                     rechecked=True,dual_checked=True,dual_confirmed=True)]
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'result.docx'
            generate_report(out,{
                'audio_name':'voice.wav','text_name':'book.docx',
                'report_policy':'dual-gigaam','verification_mode':'maximum',
                'duration':150
            },issues,0,150,scope='essential')
            doc=Document(out)
            cells=' '.join(c.text for t in doc.tables
                           for row in t.rows for c in row.cells)
            self.assertIn('не пришёл',cells)
            self.assertIn('Возможный посторонний звук',cells)
            self.assertEqual(cells.count('Возможный посторонний звук'),1)


class SimpleInterfaceContract(unittest.TestCase):
    def test_one_button_no_repair_tools_or_optional_noise_journal_prompts(self):
        html=(Path(__file__).parents[1]/'web'/'index.html').read_text(encoding='utf-8')
        js=(Path(__file__).parents[1]/'web'/'app.js').read_text(encoding='utf-8')
        for removed in ('rescanClicksBtn','rebuildReportsBtn','showAll',
                        'missingToggle','rememberVariant','clearVariants',
                        'verificationMode','glossary','pickAudio','pickText'):
            self.assertNotIn(removed,html)
            self.assertNotIn(removed,js)
        self.assertIn('id="pickFolder"',html)
        self.assertIn('id="createBtn"',html)
        self.assertIn("20,'','maximum'",js)


if __name__ == '__main__':
    unittest.main()
