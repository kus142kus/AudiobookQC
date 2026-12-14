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

    def test_compact_word_is_single_timeline_without_duplicate_findings(self):
        issues=[
            dict(event('replacement',100),severity='high',
                 expected='не пришёл',spoken='пришёл',
                 rechecked=True,dual_checked=True,dual_confirmed=True),
            dict(event('click',150),click_detector_version=8,
                 acoustic_strength=.05,acoustic_contrast=28,
                 acoustic_shape=22,acoustic_isolated_marker=True),
            dict(event('sound_event',170),score=.97,subtype='knock'),
            dict(event('omission',12),severity='review',
                 expected='не вернулся',spoken='—',
                 boundary_candidate=True),
        ]
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'ordered.docx'
            generate_report(out,{
                'audio_name':'voice.wav','text_name':'book.docx',
                'compact_reports':True,
                'report_policy':'dual-gigaam','verification_mode':'maximum',
                'duration':200
            },issues,0,200,scope='essential')
            doc=Document(out)
            cells=[r.cells for t in doc.tables[1:] for r in t.rows[1:]]
            self.assertEqual(len(cells),4, [r[0].text for r in cells])
            stamps=[r[0].text for r in cells]
            self.assertEqual(stamps,[
                '01 / 00:00:12','02 / 00:01:40',
                '03 / 00:02:30.00','04 / 00:02:50'])
            self.assertEqual(cells[1][1].text,'не пришёл')
            self.assertEqual(cells[1][2].text,'пришёл')
            self.assertIn('не подтверждено',cells[0][3].text)
            self.assertIn('Возможный щелчок',cells[2][2].text)
            prose=' '.join(p.text for p in doc.paragraphs)
            self.assertNotIn('Кандидаты: замены, пропуски',prose)
            self.assertNotIn('Дополнительно',prose)

    def test_compact_word_removes_model_debug_dashboard_but_keeps_warnings(self):
        issues=[
            {'id':f'v7-{n}', 'kind':'click','start':n*.2,'end':n*.2+.1,
             'click_detector_version':7, 'acoustic_contrast':20.,
             'acoustic_strength':.12,'acoustic_shape':13.,
             'acoustic_isolated_marker':False}
            for n in range(250)
        ]
        issues.append(dict(event('replacement',34),severity='high',
                           expected='вошёл',spoken='вышел',
                           rechecked=True,dual_checked=True,dual_confirmed=True))
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'compact.docx'
            generate_report(out,{
                'audio_name':'voice.wav','text_name':'book.docx',
                'compact_reports':True,'report_policy':'dual-gigaam',
                'verification_mode':'maximum','duration':150
            },issues,0,150,scope='essential')
            doc=Document(out)
            prose=' '.join(p.text for p in doc.paragraphs)
            table_text=' '.join(c.text for t in doc.tables
                           for row in t.rows for c in row.cells)
            self.assertIn('вошёл',table_text)
            self.assertNotIn('Возможный щелчок',table_text)
            self.assertIn('Поиск монтажных щелчков',prose)
            self.assertNotIn('Машинных гипотез',prose)
            self.assertNotIn('Независимая сверка: ',prose)
            self.assertNotIn('250 коротких импульсов',prose)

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


class ProductionBuildGuardContract(unittest.TestCase):
    def test_build_source_preflight_matches_removed_settings(self):
        source=(Path(__file__).parents[1]/'scripts'/'preflight_source.py').read_text(encoding='utf-8')
        self.assertIn("'pickFolder'",source)
        self.assertIn("'pickAudio'",source)
        self.assertIn("'pickText'",source)
        self.assertIn("'pick_file'",source)
        self.assertIn("'finalReportBtn'",source)
        self.assertNotIn("'newView','glossary'",source)
        workflow=(Path(__file__).parents[1]/'.github'/'workflows'/'fast-quality-check.yml').read_text(encoding='utf-8')
        self.assertIn('python scripts/preflight_source.py',workflow)


class ProgressAccuracyContract(unittest.TestCase):
    def test_not_yet_verified_must_never_look_like_zero_errors(self):
        js=(Path(__file__).parents[1]/'web'/'app.js').read_text(encoding='utf-8')
        self.assertIn("textContent=done?(p.high_count||0):'—'",js)
        self.assertIn("textContent=done?(p.click_count||0):'—'",js)
        self.assertIn('Результаты первой части ещё формируются',js)

class SimpleInterfaceContract(unittest.TestCase):
    def test_one_button_no_repair_tools_or_optional_noise_journal_prompts(self):
        html=(Path(__file__).parents[1]/'web'/'index.html').read_text(encoding='utf-8')
        js=(Path(__file__).parents[1]/'web'/'app.js').read_text(encoding='utf-8')
        for removed in ('rescanClicksBtn','rebuildReportsBtn','showAll',
                        'missingToggle','rememberVariant','clearVariants',
                        'verificationMode','glossary'):
            self.assertNotIn(removed,html)
            self.assertNotIn(removed,js)
        for control in ('pickFolder','pickAudio','pickText'):
            self.assertIn(f'id="{control}"',html)
        self.assertIn("invoke('pick_file',category)",js)
        self.assertIn("if(!path)return",js)
        self.assertIn("state.audio=path",js)
        self.assertIn("state.text=path",js)
        self.assertIn("state.audio=pair.audio",js)
        self.assertIn("state.text=pair.text",js)
        self.assertIn('id="createBtn"',html)
        self.assertIn("20,'','maximum'",js)


if __name__ == '__main__':
    unittest.main()
