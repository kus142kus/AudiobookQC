"""Detect the real macOS PyInstaller resource_tracker failure in native CI.

The previously published 2.0 DMG passed --test-whisper but printed:
AudiobookQC: error: unrecognized arguments: -B -S -I -c ...
multiprocessing/resource_tracker.py: UserWarning: process died unexpectedly
Such a green check is unsafe, because a real audiobook may spawn more helpers.
"""
from pathlib import Path
import ast
import unittest

from scripts.check_bundle import assert_no_frozen_child_failures

ROOT = Path(__file__).resolve().parents[1]


class FrozenMultiprocessingRegression(unittest.TestCase):
    def test_pyinstaller_tracker_dispatch_precedes_model_imports(self):
        source = (ROOT / 'run.py').read_text(encoding='utf-8')
        program = ast.parse(source)
        outer = [
            node for node in program.body
            if isinstance(node, ast.If)
            and ast.unparse(node.test) == 'not getattr(sys, \'frozen\', False)'
        ]
        self.assertEqual(len(outer), 1)
        branch = outer[0]
        self.assertTrue(branch.orelse, 'Frozen process requires an explicit bootstrap')
        calls = [
            n for statement in branch.orelse
            for n in ast.walk(statement)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == 'freeze_support'
        ]
        self.assertEqual(len(calls), 1)
        top_index = program.body.index(branch)
        imports = [
            index for index, n in enumerate(program.body)
            if isinstance(n, ast.ImportFrom)
            and n.module == 'audiobook_qc.offline'
        ]
        self.assertTrue(imports)
        self.assertLess(top_index, imports[0],
                        'freeze_support must be called before model imports')

    def test_frozen_child_crash_invalidates_green_smoke_test(self):
        for message in (
            "AudiobookQC: error: unrecognized arguments: -B -S -I -c "
            "from multiprocessing.resource_tracker import main;main(5)",
            "multiprocessing/resource_tracker.py:123: UserWarning: "
            "resource_tracker: process died unexpectedly, relaunching.",
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(RuntimeError,'multiprocessing'):
                    assert_no_frozen_child_failures(message)

    def test_nonfatal_pytorch_warnings_are_not_rejected(self):
        for message in (
            "AUDIOBOOK_QC_WHISPER_INFERENCE_OK",
            "AUDIOBOOK_QC_GIGAAM_INFERENCE_OK",
            "[ctranslate2] Tip: experimental MPS backend is available",
        ):
            assert_no_frozen_child_failures(message)


if __name__ == '__main__':
    unittest.main()
