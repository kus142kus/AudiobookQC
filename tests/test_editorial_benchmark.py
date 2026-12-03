"""Quality measurement safeguards — no model downloads and no personal recordings."""
from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('benchmark_readings', ROOT/'scripts/benchmark_readings.py')
import sys
sys.modules[spec.name] = mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class AccuracyBenchmarkTests(unittest.TestCase):
    def F(self, t, kind='replacement', importance='high'):
        return mod.Finding(t, kind, importance=importance)

    def test_6_hours_absolute_timestamps(self):
        self.assertEqual(mod.seconds('06:12:31'), 22351)
        self.assertEqual(mod.hhmmss(22351), '06:12:31')
        self.assertEqual(mod.seconds('00:00:02,250'), 2.25)
        self.assertEqual(mod.seconds('02:03'), 123)

    def test_invalid_timestamp_must_not_be_silently_rounded(self):
        for value in ('00:60:01', '00:10:60', '-3', '6:88', 'garbage'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                mod.seconds(value)

    def test_empty_clean_recording_is_not_reported_as_having_errors(self):
        result = mod.evaluate([], [], duration_hours=0.5)
        self.assertEqual(result['totals']['true_positive'], 0)
        self.assertEqual(result['totals']['false_positive'], 0)
        self.assertEqual(result['totals']['false_negative'], 0)
        self.assertEqual(result['precision'], 1.0)

    def test_app_misses_everything(self):
        result = mod.evaluate([self.F(50)], [], duration_hours=1)
        self.assertEqual(result['precision'], 0)
        self.assertEqual(result['recall'], 0)
        self.assertEqual(len(result['missed']), 1)

    def test_duplicate_findings_do_not_count_twice(self):
        result = mod.evaluate([self.F(60)], [self.F(60), self.F(61)])
        self.assertEqual(result['totals']['true_positive'], 1)
        self.assertEqual(result['totals']['false_positive'], 1)
        self.assertEqual(result['precision'], .5)

    def test_one_to_one_matching_can_reassign_nearby_predictions(self):
        # Greedy nearest-neighbour would leave one truth unmatched here.
        result = mod.evaluate([self.F(0), self.F(6)], [self.F(3), self.F(0)], tolerance=3)
        self.assertEqual(result['totals']['true_positive'], 2)
        self.assertEqual(result['totals']['false_negative'], 0)

    def test_distant_false_alarm_not_confirmed(self):
        result = mod.evaluate([self.F(60)], [self.F(66)], tolerance=5)
        self.assertEqual(result['totals']['true_positive'], 0)
        self.assertEqual(result['totals']['false_positive'], 1)
        self.assertEqual(result['totals']['false_negative'], 1)

    def test_same_timestamp_wrong_word_is_not_word_level_true_positive(self):
        truth=[mod.Finding(60,'replacement','остался','ушёл')]
        wrong=[mod.Finding(60,'replacement','остался','пропал')]
        # Legacy metrics are explicitly localization-only; strict evaluation
        # must not award accuracy to a wrong replacement at the right second.
        approximate=mod.evaluate(truth,wrong)
        self.assertEqual(approximate['totals']['true_positive'],1)
        self.assertIn('localization',approximate['policy']['metric_scope'])
        exact=mod.evaluate(truth,wrong,strict_text=True,strict_kind=True)
        self.assertEqual(exact['totals']['true_positive'],0)
        self.assertEqual(exact['totals']['false_positive'],1)
        self.assertEqual(exact['totals']['false_negative'],1)


    def test_strict_accuracy_does_not_conflate_yo_with_e(self):
        # Lexical meaning changes: "всё" and "все" can sound different.
        # A wrong reading at the right second is still a missed error and
        # a false alarm in strict word-level editorial measurement.
        truth = [mod.Finding(60, 'replacement', 'всё', 'все')]
        predicted = [mod.Finding(60, 'replacement', 'все', 'всё')]
        score = mod.evaluate(truth, predicted, strict_kind=True, strict_text=True)
        self.assertEqual(score['totals']['true_positive'], 0)
        self.assertEqual(score['totals']['false_positive'], 1)
        self.assertEqual(score['totals']['false_negative'], 1)

    def test_strict_text_rejects_missing_human_labels(self):
        truth=[mod.Finding(30,'replacement','как','когда')]
        missing=[mod.Finding(30,'replacement')]
        with self.assertRaisesRegex(ValueError,'expected AND heard'):
            mod.evaluate(truth,missing,strict_text=True,strict_kind=True)

    def test_strict_word_benchmark_on_manually_annotated_pair(self):
        truth=[mod.Finding(30,'replacement','как','когда'),
               mod.Finding(91,'omission','не мог прийти','—')]
        found=[mod.Finding(31,'replacement','как','когда'),
               mod.Finding(92,'omission','не мог прийти','—')]
        stats=mod.evaluate(truth,found,strict_kind=True,strict_text=True)
        self.assertEqual(stats['precision'],1.0)
        self.assertEqual(stats['recall'],1.0)
        self.assertTrue(stats['policy']['strict_text'])

    def test_strict_accuracy_measures_audio_clicks_without_dummy_words(self):
        # A click has no "heard" word. Demanding fake text would make
        # father click recall unmeasurable in the combined report.
        truth=[
            mod.Finding(40, 'click'),
            mod.Finding(80, 'replacement', 'сказал', 'сделал'),
        ]
        predicted=[
            mod.Finding(40.03, 'click', importance='review'),
            mod.Finding(50, 'click', importance='review'),
            mod.Finding(80.3, 'replacement', 'сказал', 'сделал'),
        ]
        result=mod.evaluate(truth,predicted,strict_kind=True,strict_text=True,
                            duration_hours=.5,tolerance=1)
        self.assertEqual(result['totals']['true_positive'],2)
        self.assertEqual(result['totals']['false_positive'],1)
        self.assertEqual(result['totals']['false_negative'],0)
        self.assertEqual(result['false_alerts_per_hour'],2)
        self.assertIn('clicks',result['policy']['metric_scope'])

    def test_low_confidence_clicks_are_counted_not_filtered_out(self):
        # No model candidate can disappear before measuring false alerts;
        # minor word spelling may still be excluded as editorial noise.
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'mixed.csv'
            path.write_text('time,kind,importance\\n'
                            '00:01:00,щелчок,review\\n'
                            '00:01:10,mouth_click,low\\n'
                            '00:01:20,звук,review\\n'
                            '00:01:30,замена,review\\n',encoding='utf-8')
            items, ignored=mod.load_csv(path)
            self.assertEqual(len(items),2)
            self.assertEqual({x.kind for x in items},{'click'})
            self.assertEqual(ignored,2)

    def test_click_never_matches_wrong_reading_with_same_timestamp(self):
        words=[mod.Finding(60,'replacement','как','когда')]
        clicks=[mod.Finding(60,'click')]
        result=mod.evaluate(words,clicks,strict_text=True,strict_kind=False)
        self.assertEqual(result['totals']['true_positive'],0)

    def test_strict_kind_prevents_bogus_category_success(self):
        truth = [self.F(10, 'negation')]
        predictions = [self.F(10, 'replacement')]
        self.assertEqual(mod.evaluate(truth, predictions, strict_kind=True)['recall'], 0)
        self.assertEqual(mod.evaluate(truth, predictions, strict_kind=False)['recall'], 1)

    def test_minor_findings_excluded_unless_explicitly_enabled(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/'findings.csv'
            with p.open('w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=['time','kind','importance'])
                writer.writeheader()
                writer.writerow(dict(time='00:01:00', kind='replacement', importance='high'))
                writer.writerow(dict(time='00:01:10', kind='sound', importance='review'))
            main, skipped = mod.load_csv(p)
            self.assertEqual((len(main), skipped), (1, 1))
            all_, skipped = mod.load_csv(p, include_minor=True)
            self.assertEqual((len(all_), skipped), (2, 0))

    def test_unverified_findings_are_not_promoted_to_proven(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/'extracted.csv'
            p.write_text('time,kind,importance\n00:10:00,replacement,review\n', encoding='utf-8')
            findings, ignored = mod.load_csv(p)
            self.assertEqual(findings, [])
            self.assertEqual(ignored, 1)

    def test_invalid_severity_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)/'invalid.csv'
            p.write_text('time,importance\n00:01:02,absolutely-certain-AI\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'unknown importance'):
                mod.load_csv(p)

    def test_csv_reports_and_word_report(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            truth = d/'truth.csv'
            found = d/'found.csv'
            truth.write_text('time,kind,expected,heard,importance\n'
                             '00:01:20,замена,кошка,ложка,high\n'
                             '00:02:20,пропуск,очень важный,нет,high\n', encoding='utf-8')
            found.write_text('time,kind,expected,heard,importance\n'
                             '00:01:22,замена,кошка,ложка,high\n'
                             '00:04:00,замена,дом,том,high\n', encoding='utf-8')
            output = d/'summary.json'
            report = d/'summary.docx'
            self.assertEqual(mod.main(['--truth',str(truth), '--findings',str(found),
                                       '--output',str(output), '--docx',str(report),
                                       '--duration-hours','0.1']), 0)
            stats = json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual(stats['precision'], 0.5)
            self.assertEqual(stats['recall'], 0.5)
            self.assertEqual(stats['totals']['false_negative'], 1)
            from docx import Document
            doc = Document(report)
            self.assertTrue(doc.tables)
            self.assertIn('00:02:20', doc.tables[0].rows[1].cells[0].text)

    def test_threshold_gate_fails_when_accuracy_is_low(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d/'truth.csv').write_text('time,importance\n00:01:00,high\n',encoding='utf-8')
            (d/'found.csv').write_text('time,importance\n00:02:00,high\n',encoding='utf-8')
            self.assertEqual(mod.main(['--truth',str(d/'truth.csv'),
                                       '--findings',str(d/'found.csv'),
                                       '--output',str(d/'summary.json'),
                                       '--min-precision','0.9']), 2)
            self.assertTrue((d/'summary.json').exists())

    def test_extract_word_rows_marked_review_not_confirmed(self):
        from docx import Document
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            doc = Document()
            table = doc.add_table(rows=1, cols=4)
            for cell, text in zip(table.rows[0].cells,
                                  ('Таймкод', 'По тексту', 'Распознано', 'Что проверить')):
                cell.text = text
            for cell, text in zip(table.add_row().cells,
                                  ('06:14:32', 'я вернулся', 'я отвернулся', 'замена')):
                cell.text = text
            source = d/'report.docx'
            dest = d/'extracted.csv'
            doc.save(source)
            self.assertEqual(mod.extract_docx(source,dest),1)
            data, ignored = mod.load_csv(dest)
            self.assertEqual((data, ignored), ([], 1))
            data, ignored = mod.load_csv(dest, include_minor=True)
            self.assertEqual(data[0].time, 6*3600+14*60+32)


if __name__ == '__main__':
    unittest.main()
