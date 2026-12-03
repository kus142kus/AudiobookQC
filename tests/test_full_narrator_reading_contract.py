"""Narrator acceptance: no silent ASR blind spot, no lost major word slip.

These fixtures exercise classification and exact Word contract. They do NOT
claim that synthetic ASR guesses establish real speech or prosodic accuracy.
"""
from pathlib import Path
import tempfile
import unittest

from docx import Document

from audiobook_qc.analysis import (
    compare, high_impact_unconfirmed, high_impact_word_contrast,
    low_value_difference,
)
from audiobook_qc.report import generate_report, _listening_priority


def text_of(doc):
    return (' '.join(p.text for p in doc.paragraphs) + ' ' +
            ' '.join(cell.text for table in doc.tables
                     for row in table.rows for cell in row.cells))


class UnalignedRecordingContract(unittest.TestCase):
    def test_empty_second_and_third_parts_have_distinct_real_time_ranges(self):
        manuscript = ['книга', 'содержит', 'важные', 'слова']
        parts = []
        for start, end in ((1200, 2400), (2400, 3600)):
            issues, cursor, details = compare(
                manuscript, [], cursor=2,
                part_start=start, part_end=end,
                is_final_part=end == 3600)
            self.assertEqual(cursor, 2)
            self.assertTrue(details['alignment_failure'])
            self.assertEqual(len(issues), 1)
            self.assertEqual((issues[0]['start'], issues[0]['end']),
                             (start, end))
            self.assertTrue(issues[0]['alignment_failure'])
            parts.extend(issues)
        self.assertNotEqual(parts[0]['id'], parts[1]['id'])
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'unverified.docx'
            generate_report(out, {
                'audio_name': 'sample.mp3',
                'text_name': 'sample.docx',
                'report_policy': 'dual-gigaam'
            }, parts, 1200, 3600, scope='essential')
            body = text_of(Document(out))
            self.assertIn('00:20:00', body)
            self.assertIn('00:40:00', body)
            self.assertIn('Речь не распознана', body)
            self.assertIn('Рукопись не сверена', body)
            self.assertIn('проверка неполная', body)
            self.assertNotIn('По выбранным критериям серьёзных кандидатов нет. Это НЕ гарантирует отсутствия ошибок.\n', '')

    def test_empty_initial_part_also_reports_correct_range(self):
        issues, _, _ = compare(
            ['текст'], [], part_start=0, part_end=600,
            is_final_part=True)
        self.assertEqual(issues[0]['start'], 0)
        self.assertEqual(issues[0]['end'], 600)


class ShortSemanticsContract(unittest.TestCase):
    def issue(self, spoken, expected, start=80.0, **extra):
        data = {
            'id': f'candidate-{spoken}-{expected}',
            'kind': 'replacement', 'severity': 'review',
            'start': start, 'end': start + .4,
            'spoken': spoken, 'expected': expected,
            'before_anchor': 'но потом человек',
            'after_anchor': 'и снова сказал',
            'dual_checked': True, 'dual_confirmed': False,
            'rechecked': True,
        }
        data.update(extra)
        return data

    def test_action_and_subject_changes_are_not_silently_discarded(self):
        pairs = [
            ('мог', 'смог'), ('встал', 'стал'),
            ('сделала', 'сделал'), ('прочитала', 'прочитали'),
            ('сделали', 'сделал'), ('как', 'когда'),
            ('где', 'куда'), ('делал', 'переделал'),
        ]
        for spoken, expected in pairs:
            with self.subTest(spoken=spoken, expected=expected):
                self.assertTrue(
                    high_impact_word_contrast(spoken, expected),
                    (spoken, expected))
                self.assertTrue(high_impact_unconfirmed(
                    self.issue(spoken, expected)))
                self.assertGreaterEqual(
                    _listening_priority(self.issue(spoken, expected)), 390)

    def test_unanchored_ambiguous_audio_must_not_be_promoted(self):
        item = self.issue('мог','смог',before_anchor='',after_anchor='')
        self.assertFalse(high_impact_unconfirmed(item))

    def test_pronunciation_and_weak_endings_stay_out_of_important_queue(self):
        pairs = [
            ('аббату', 'абату'), ('прелата', 'прилата'),
            ('Габриэль', 'Габриель'), ('несчастия', 'несчастья'),
            ('страдание', 'страдания'), ('компания', 'кампания'),
        ]
        for spoken, expected in pairs:
            with self.subTest(spoken=spoken, expected=expected):
                self.assertFalse(
                    high_impact_word_contrast(spoken, expected))
                self.assertFalse(high_impact_unconfirmed(
                    self.issue(spoken, expected)))

    def test_primary_word_distinguishes_unverified_semantic_from_proven(self):
        important = self.issue('мог','смог')
        noise = self.issue('аббату','абату',start=83)
        with tempfile.TemporaryDirectory() as td:
            project = {
                'audio_name':'segment.mp3',
                'text_name':'segment.docx',
                'report_policy':'dual-gigaam',
                'verification_mode':'thorough'
            }
            main = Path(td) / 'main.docx'
            full = Path(td) / 'extra.docx'
            generate_report(main, project, [noise, important], 0, 120,
                            scope='essential')
            generate_report(full, project, [noise, important], 0, 120,
                            scope='full')
            text_main = text_of(Document(main))
            text_full = text_of(Document(full))
            self.assertIn('мог',text_main)
            self.assertIn('смог',text_main)
            self.assertIn('неподтверждённые',text_main)
            self.assertNotIn('аббату',text_main)
            self.assertIn('аббату',text_full)


if __name__ == '__main__':
    unittest.main()
