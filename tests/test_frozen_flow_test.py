"""Real local DOCX+MP3 processing plumbing smoke; ASR output is deterministic.

The package additionally runs this probe from the FROZEN executable, while
separate flags exercise the actual Whisper and GigaAM inference engines.
"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from audiobook_qc.frozen_flow_test import smoke_two_files


class NarratorMacSmokeContract(unittest.TestCase):
    def test_create_two_file_project_and_both_editorial_word_reports(self):
        smoke_two_files()


if __name__ == "__main__":
    unittest.main()
