"""Final Mac narrator review ergonomics and low-noise stress checks.

No microphone, external model downloads or user's private audiobook required.
"""
import math
import unittest

from audiobook_qc.desktop_web import review_clip_window
from audiobook_qc.linguistics import glossary_lines


class FocusedAudioReviewTests(unittest.TestCase):
    def test_ordinary_one_word_error_starts_close_to_timecode(self):
        start,length=review_clip_window(
            {'start':7212.0,'end':7212.5,'kind':'replacement'},10800)
        self.assertAlmostEqual(start,7206.0)
        self.assertGreaterEqual(start+length,7240)
        self.assertLess(length,45)

    def test_very_first_word_is_not_negative(self):
        start,length=review_clip_window({'start':0.8,'end':1.2},500)
        self.assertEqual(start,0.0)
        self.assertGreater(length,20)

    def test_error_near_end_keeps_playable_tail(self):
        start,length=review_clip_window({'start':99.95,'end':100},100)
        self.assertGreaterEqual(start,0)
        self.assertLessEqual(start+length,100.001)
        self.assertGreater(length,5)

    def test_paragraph_omission_includes_more_context_without_hours(self):
        start,length=review_clip_window(
            {'start':2300,'end':2430,'kind':'omission','long_discrepancy':True},
            10800)
        self.assertEqual(start,2284.0)
        self.assertLessEqual(length,150)
        self.assertGreaterEqual(start+length,2430)

    def test_boundary_report_has_time_near_real_joint(self):
        start,length=review_clip_window(
            {'start':1200,'end':1210,'boundary_candidate':True},10800)
        self.assertLessEqual(start,1185)
        self.assertGreater(start+length,1230)

    def test_bad_timestamps_fail_closed(self):
        for bad in (float('nan'),float('inf')):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                review_clip_window({'start':bad,'end':bad},10800)
        with self.assertRaises(ValueError):
            review_clip_window({'start':200},0)


class RussianStressGlossaryTests(unittest.TestCase):
    def test_natural_yo_has_known_stress_without_extra_marks(self):
        entries=glossary_lines('Потёмкин\nтяжёлый\nлиса\n')
        self.assertEqual(entries['потемкин']['accent'],1)
        self.assertEqual(entries['тяжелый']['accent'],1)
        self.assertIsNone(entries['лиса']['accent'])

    def test_conflicting_manual_accent_never_infers_a_single_stress(self):
        data=glossary_lines('по́лёт')
        self.assertIsNone(data['полет']['accent'])


if __name__=="__main__":
    unittest.main()
