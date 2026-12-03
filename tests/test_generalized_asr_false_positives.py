"""Cross-book ASR noise contract: NOT a memorized list from the 16_10 chapter.

These synthetic pairs were NOT in father's report. They confirm that ASR
orthography conventions transfer to new names/words, without hiding semantic
changes or treating model text as acoustic proof.
"""
from pathlib import Path
import tempfile
import unittest

from docx import Document

from audiobook_qc.analysis import (
    asr_vowel_uncertainty, asr_consonant_uncertainty,
    effective_severity,
    low_value_difference,
    pronunciation_equivalence,
)
from audiobook_qc.dual_engine import classify_independent
from audiobook_qc.report import generate_report


def candidate(expected, spoken, n=1):
    return dict(
        id=str(n), kind="replacement", severity="high",
        expected=expected, spoken=spoken, start=float(n * 10),
        end=float(n * 10 + 1), rechecked=True,
        dual_checked=True, dual_confirmed=True,
        before_anchor="он сказал это", after_anchor="в тот момент",
    )


class GeneralPhoneticSpellingRegression(unittest.TestCase):
    def test_new_names_transliterated_after_vowel(self):
        for expected, spoken in (
            ("Мариель", "Мариэль"),
            ("Натаниеля", "Натаниэля"),
            ("Ариель", "Ариэль"),
            ("Эммануэль", "Эммануель"),
        ):
            with self.subTest(expected=expected, spoken=spoken):
                self.assertIsNotNone(pronunciation_equivalence(spoken, expected))
                self.assertTrue(low_value_difference(spoken, expected))
                self.assertEqual(effective_severity(candidate(expected, spoken)), "review")

    def test_new_doubled_consonants_general_not_specific_abbot(self):
        for expected, spoken in (
            ("колонна", "колона"),
            ("кассиром", "касиpом".replace("p", "р")),
            ("ассистент", "асистент"),
            ("пассажир", "пасажир"),
        ):
            with self.subTest(expected=expected, spoken=spoken):
                self.assertFalse(low_value_difference(spoken, expected))
                self.assertTrue(asr_consonant_uncertainty(spoken, expected))
                self.assertEqual(effective_severity(candidate(expected, spoken)), "review")

    def test_new_tsy_tsi_surnames_and_ordinary_tokens(self):
        for expected, spoken in (
            ("Цыганов", "Циганов"),
            ("Цыбульский", "Цибульский"),
            ("цыплёнок", "циплёнок"),
        ):
            with self.subTest(expected=expected, spoken=spoken):
                self.assertTrue(low_value_difference(spoken, expected))

    def test_weak_vowel_suspects_stay_in_full_review_not_disappear(self):
        for expected, spoken in (
            ("ризницу", "резницу"),
            ("физиология", "фезиология"),
            ("поговорили", "паговорили"),
            ("побережье", "пабережье"),
            ("мелодичный", "мялодичный"),
            ("фезиология", "фязиология"),
        ):
            with self.subTest(expected=expected, spoken=spoken):
                self.assertFalse(low_value_difference(spoken, expected))
                self.assertTrue(asr_vowel_uncertainty(spoken, expected))
                self.assertEqual(effective_severity(candidate(expected, spoken)), "review")

    def test_semantically_important_small_differences_not_suppressed(self):
        for expected, spoken in (
            ("важность", "важная"),
            ("войти", "выйти"),
            ("включить", "выключить"),
            ("примирение", "примерение"),
            ("пребывать", "прибывать"),
            ("преклонить", "приклонить"),
            ("когда", "как"),
            ("лиса", "леса"),
            ("пить", "петь"),
            ("лес", "ляс"),  # a short word is NOT an orthographic artifact
            ("сел", "сял"),
            ("не пришёл", "пришёл"),
            ("без света", "со светом"),
            ("открыл", "закрыл"),
        ):
            with self.subTest(expected=expected, spoken=spoken):
                self.assertFalse(low_value_difference(spoken, expected))
                self.assertFalse(asr_vowel_uncertainty(spoken, expected))
                self.assertEqual(effective_severity(candidate(expected, spoken)), "high")

    def test_real_words_with_doubled_consonants_are_not_erased(self):
        for expected, spoken in (("страна", "странна"), ("длина", "длинна"),
                                 ("сумой", "суммой")):
            with self.subTest(expected=expected, spoken=spoken):
                self.assertFalse(low_value_difference(spoken, expected))
                self.assertTrue(asr_consonant_uncertainty(spoken, expected))
                self.assertEqual(effective_severity(candidate(expected, spoken)), "review")

    def test_name_consonant_e_to_eh_not_silently_equivalent(self):
        for expected, spoken in (("Надеть", "Надэть"), ("Ренева", "Рэнэва")):
            with self.subTest(expected=expected, spoken=spoken):
                self.assertFalse(low_value_difference(spoken, expected))

    def test_full_export_drops_spelling_noise_but_preserves_vowel_uncertainty(self):
        items=[
            candidate("Натаниель", "Натаниэль", 1),
            candidate("колонна", "колона", 2),
            candidate("Цыганов", "Циганов", 3),
            candidate("физиология", "фезиология", 4),
            candidate("мелодичный", "мялодичный", 6),
            candidate("важность", "важная", 5),
        ]
        project={"audio_name":"another_book.mp3", "text_name":"another_book.docx",
                 "report_policy":"dual-gigaam", "verification_mode":"maximum",
                 "duration":1200}
        with tempfile.TemporaryDirectory() as temp:
            main=Path(temp)/"essential.docx"
            full=Path(temp)/"full.docx"
            generate_report(main, project, items, 0, 1200, scope="essential")
            generate_report(full, project, items, 0, 1200, scope="full")
            content=lambda p: " ".join(
                cell.text for table in Document(p).tables
                for row in table.rows for cell in row.cells)
            primary=content(main)
            detailed=content(full)
            for spelling in ("Натаниэль", "колона", "Циганов", "фезиология", "мялодичный"):
                self.assertNotIn(spelling, primary)
            self.assertIn("важность", primary)
            self.assertIn("фезиология", detailed)
            self.assertIn("мялодичный", detailed)
            for spelling in ("Натаниэль", "Циганов"):
                self.assertNotIn(spelling, detailed)
            self.assertIn("колона", detailed)

    def test_two_asr_decoders_are_not_acoustic_proof_of_a_name_error(self):
        item=candidate("Мариель", "Мариэль")
        secondary=classify_independent(item, "он сказал это Мариэль в тот момент")
        # Raw models can agree on the wrong orthography; editorial severity
        # must independently reject a rerecording request.
        self.assertNotEqual(effective_severity(secondary), "high")


if __name__=="__main__":
    unittest.main()
