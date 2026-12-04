"""A Mac folder with ONE manuscript and ONE audio must open even if Word is open."""
from pathlib import Path
import tempfile
import unittest

from audiobook_qc.desktop_web import discover_input_pair


class FatherTwoRealFilesTests(unittest.TestCase):
    def test_word_open_lock_file_and_macos_appledouble_are_not_second_manuscripts(self):
        with tempfile.TemporaryDirectory() as td:
            folder=Path(td)
            book=folder/'Глава 16.docx'
            audio=folder/'Глава 16.mp3'
            book.write_bytes(b'placeholder')
            audio.write_bytes(b'placeholder')
            (folder/'~$Глава 16.docx').write_bytes(b'Word owner lock')
            (folder/'._Глава 16.docx').write_bytes(b'AppleDouble')
            (folder/'._Глава 16.mp3').write_bytes(b'AppleDouble')
            (folder/'.DS_Store').write_bytes(b'Finder metadata')
            found=discover_input_pair(folder)
            self.assertTrue(Path(found['text']).samefile(book))
            self.assertTrue(Path(found['audio']).samefile(audio))

    def test_two_real_documents_still_cannot_be_guessed(self):
        with tempfile.TemporaryDirectory() as td:
            folder=Path(td)
            (folder/'first.docx').write_bytes(b'book')
            (folder/'second.docx').write_bytes(b'book')
            (folder/'voice.mp3').write_bytes(b'audio')
            with self.assertRaisesRegex(ValueError,'текстовых документов: 2'):
                discover_input_pair(folder)

    def test_two_real_audio_files_still_cannot_be_guessed(self):
        with tempfile.TemporaryDirectory() as td:
            folder=Path(td)
            (folder/'book.docx').write_bytes(b'book')
            (folder/'voice.mp3').write_bytes(b'audio')
            (folder/'voice-final.wav').write_bytes(b'audio')
            with self.assertRaisesRegex(ValueError,'аудиофайлов: 2'):
                discover_input_pair(folder)


if __name__=='__main__':
    unittest.main()


class ExplicitFileDialogContract(unittest.TestCase):
    def test_select_audio_and_text_from_different_directories(self):
        # The Python bridge was already capable of separate file selection.
        # Smoke it with the platform dialog mocked: no Mac is needed here.
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from audiobook_qc.desktop_web import Bridge
        bridge=Bridge.__new__(Bridge)
        bridge.window=Mock()
        paths=['/media/voice.mp3','/manuscripts/book.docx']
        bridge.window.create_file_dialog.side_effect=[[paths[0]],[paths[1]]]
        # Runs in pure-dependency CI too, without requiring the Qt/webview app.
        webview=SimpleNamespace(OPEN_DIALOG='test-open-dialog')
        with patch.dict(sys.modules, {'webview':webview}):
            self.assertEqual(bridge.pick_file('audio'),paths[0])
            self.assertEqual(bridge.pick_file('text'),paths[1])
        self.assertEqual(bridge.window.create_file_dialog.call_count,2)
        for args,kwargs in bridge.window.create_file_dialog.call_args_list:
            self.assertEqual(args[0],webview.OPEN_DIALOG)
            self.assertFalse(kwargs['allow_multiple'])

    def test_cancel_does_not_replace_selected_path(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from audiobook_qc.desktop_web import Bridge
        bridge=Bridge.__new__(Bridge)
        bridge.window=Mock()
        bridge.window.create_file_dialog.return_value=[]
        with patch.dict(sys.modules, {'webview':SimpleNamespace(OPEN_DIALOG='test-open')}):
            self.assertEqual(bridge.pick_file('audio'),'')
            self.assertEqual(bridge.pick_file('text'),'')
        with self.assertRaisesRegex(ValueError,'Неизвестный тип'):
            bridge.pick_file('other')
