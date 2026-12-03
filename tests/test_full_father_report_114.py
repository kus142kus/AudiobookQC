"""Regression from ALL 114 main rows and 8 unconfirmed rows in the user's
actual 23-page Word report (03.12.2026), not a 19-row cherry-picked sample.

IMPORTANT: report rows are model hypotheses, not listening-labelled truth.
This tests ONLY improved editorial triage and that serious candidates remain.
"""
from pathlib import Path
import tempfile
import unittest

from docx import Document

from audiobook_qc.analysis import (
    effective_severity, fragile_negation_segmentation, high_impact_unconfirmed,
    low_value_difference,
)
from audiobook_qc.report import generate_report


FIXTURE = Path(__file__).parent / "fixtures" / "father_complete_16_10_114.txt"


def _seconds(s):
    h, m, sec = map(int, s.split(":"))
    return h * 3600 + m * 60 + sec


def load_report():
    text = FIXTURE.read_text(encoding="utf-8").splitlines()
    main, optional = [], []
    mode = "main"
    for line in text:
        if not line.strip():
            continue
        if line.startswith("# UNCONFIRMED REVIEW"):
            mode = "optional"
            continue
        if line.startswith("#"):
            continue
        fields = line.split("|")
        if mode == "main":
            stamp, expected, spoken = fields
            kind, checked, confirmed = "replacement", True, True
        else:
            stamp, kind, expected, spoken = fields
            checked, confirmed = True, False
        issue = dict(
            id=f"row-{len(main)+len(optional):03d}",
            kind=kind, severity="high" if mode == "main" else "review",
            start=_seconds(stamp), end=_seconds(stamp) + 0.4,
            expected=expected, spoken=spoken,
            dual_checked=checked, dual_confirmed=confirmed, rechecked=checked,
            before_anchor="известные соседние слова",
            after_anchor="в следующем предложении",
            book_context="Контекст проверяется по исходной рукописи.",
        )
        (main if mode == "main" else optional).append(issue)
    return main, optional


def text_tables(path):
    d = Document(path)
    return " ".join(
        cell.text for table in d.tables for row in table.rows for cell in row.cells)


class CompleteFatherReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main, cls.optional = load_report()

    def test_exact_row_count_and_full_time_window(self):
        self.assertEqual(len(self.main), 114)
        self.assertEqual(len(self.optional), 8)
        self.assertEqual(self.main[0]["expected"], "аббату")
        self.assertEqual(self.main[-1]["expected"], "тюфяка")
        self.assertGreater(self.main[-1]["start"], 2 * 3600 + 50 * 60)

    def test_repeated_formal_variants_not_main_corrections(self):
        self.assertEqual(sum("габриел" in x["expected"].lower() for x in self.main), 41)
        self.assertEqual(sum(x["expected"].lower().startswith("прелат") for x in self.main), 12)
        for expected, spoken in [
            ("Габриель", "Габриэль"),
            ("Габриеля", "Габриэля"),
            ("прелат", "Прилат"),
            ("прелат", "Прилад"),
            ("прелата", "Прилата"),
            ("аббату", "абату"),
            ("патер", "паттер"),
            ("Роден", "Родэн"),
            ("Филемона", "Филимона"),
            ("Адриенна", "Адриэна"),
            ("полунагого", "полуногого"),
            ("Балейнье", "Балинье"),
            ("Балейнье", "Баленье"),
            ("облаткой", "обладкой"),
        ]:
            with self.subTest(expected=expected, spoken=spoken):
                item = dict(self.main[0], expected=expected, spoken=spoken)
                self.assertEqual(effective_severity(item), "review")

    def test_important_word_changes_must_still_be_high_priority(self):
        critical = [
            ("важность", "важная"), ("встал", "стал"),
            ("мог", "смог"), ("сделала", "сделал"),
            ("принесенной", "произнесенной"), ("V", "шестому"),
            ("ни", "не"), ("не", "—"),
        ]
        for expected, spoken in critical:
            with self.subTest(expected=expected, spoken=spoken):
                kind = "omission" if spoken == "—" else "replacement"
                item = dict(self.main[0], kind=kind, expected=expected, spoken=spoken)
                self.assertEqual(effective_severity(item), "high")
                self.assertFalse(low_value_difference(spoken, expected))

    def test_unconfirmed_fake_segmentation_vs_actual_negative_omission(self):
        suspect = self.optional[2]  # "онемев" / "а не мев"
        self.assertTrue(fragile_negation_segmentation(
            suspect["spoken"], suspect["expected"]))
        self.assertFalse(high_impact_unconfirmed(suspect))
        omission = self.optional[3]  # "не" / no speech
        self.assertTrue(high_impact_unconfirmed(omission))
        long_omission = self.optional[5]  # tаганчики ... / no speech
        self.assertTrue(high_impact_unconfirmed(long_omission))

    def test_complete_real_report_export_is_sanitized_without_destroying_signal(self):
        # The old export listed all 114 as main corrections. A new review
        # must demonstrably reduce repeated spelling hypotheses without
        # suppressing semantically distinct phrases and whole omissions.
        with tempfile.TemporaryDirectory() as directory:
            main_path = Path(directory) / "main.docx"
            full_path = Path(directory) / "full.docx"
            project = {
                "audio_name": "16_10.mp3", "text_name": "16_10.docx",
                "report_policy": "dual-gigaam", "verification_mode": "thorough",
                "duration": 10517,
            }
            issues = self.main + self.optional
            generate_report(main_path, project, issues, 0, 10517,
                            final=True, scope="essential")
            generate_report(full_path, project, issues, 0, 10517,
                            final=True, scope="full")
            primary = Document(main_path)
            primary_rows = primary.tables[1].rows[1:]
            primary_count = len(primary_rows)
            print(f"COMPLETE_FATHER_WORD_TRIAGE: old=114 new={primary_count}; "
                  "NOT verified real audio precision", flush=True)
            self.assertLess(primary_count, 65)
            self.assertGreaterEqual(primary_count, 6)
            main_text = text_tables(main_path)
            full_text = text_tables(full_path)
            for spelling in ("Габриэль", "Габриэля", "Прилат", "прилата",
                             "Прилад", "паттер", "Родэн", "Филимона",
                             "Адриэна", "Балинье", "Баленье", "обладкой"):
                self.assertNotIn(spelling, main_text)
            for expected, spoken in [
                ("важность", "важная"), ("встал", "стал"),
                ("мог", "смог"), ("сделала", "сделал"),
                ("принесенной", "произнесенной"), ("V", "шестому"),
            ]:
                self.assertIn(expected, main_text)
                self.assertIn(spoken, main_text)
            # Full journal preserves weak vowels/grammatical uncertainties.
            for spelling in ("Прилат", "ризницу", "полуногого"):
                self.assertIn(spelling, full_text)
            # Serious undecided gaps must NOT disappear from short report.
            for fragment in ("таганчики", "расширенной", "не"):
                self.assertIn(fragment, main_text)


if __name__ == "__main__":
    unittest.main()
