"""Offline end-to-end *plumbing* probe for a frozen narrator installation.

This checks the user's two-file DOCX + MP3 workflow, local FFmpeg, project
creation, independent-verification plumbing, pause-proof JSON checkpoints and
only the two actionable Word reports. It deliberately injects deterministic mock transcripts:
model inference is tested separately by --test-whisper / --test-gigaam and
this does NOT measure recognition accuracy or actual Russian word stress.

All sources, projects and outputs live in a temporary directory, never in the
father's home folder. No network calls.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import subprocess
import tempfile
import wave
from unittest.mock import patch


TEXT = (
    "Вчера мы собрались в большом городе и обсудили важные новости. "
    "Затем друзья отправились к старому мосту чтобы посмотреть на реку "
    "и проверить что все письма доставлены вовремя. На следующий день "
    "они вернулись в родной город и продолжили путешествие без лишних разговоров."
)


def smoke_two_files() -> None:
    from docx import Document
    from .analysis import tokenize
    from .offline import offline_environment
    from . import worker
    from .desktop import create_project
    from .desktop_web import discover_input_pair, Bridge
    from . import dual_engine
    from . import events

    offline_environment()
    with tempfile.TemporaryDirectory(prefix="aqc-e2e-private-") as dirname:
        folder = Path(dirname)
        inputs = folder / "two-files"
        inputs.mkdir()
        isolated_data = folder / "private-projects"
        isolated_data.mkdir()

        manuscript = inputs / "Книга.docx"
        document = Document()
        document.add_paragraph(TEXT)
        document.save(manuscript)
        assert TEXT in worker.source_text(manuscript), "Real DOCX read corrupted text"

        wav = folder / "tone.wav"
        with wave.open(str(wav), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(16000)
            # Fixed 8s waveform with no speech; speech outputs are injected,
            # since correctness of ASR is tested separately using real models.
            from array import array
            samples = array("h", (
                int(2200 * math.sin(2 * math.pi * 440 * i / 16000))
                for i in range(8 * 16000)
            ))
            import sys
            if sys.byteorder != "little":
                samples.byteswap()
            stream.writeframes(samples.tobytes())

        audio = inputs / "Озвучка.mp3"
        command = [worker.get_ffmpeg(), "-hide_banner", "-loglevel", "error",
                   "-y", "-i", str(wav), "-codec:a", "libmp3lame",
                   "-b:a", "64k", str(audio)]
        result = subprocess.run(command, capture_output=True, timeout=40,
                                **worker.quiet_subprocess_kwargs())
        if result.returncode or not audio.is_file() or audio.stat().st_size < 100:
            raise RuntimeError("Bundled FFmpeg cannot create test MP3: " +
                               result.stderr.decode("utf-8", "replace")[-1200:])
        selected = discover_input_pair(inputs)
        assert Path(selected["audio"]).samefile(audio)
        assert Path(selected["text"]).samefile(manuscript)

        # The correction 'городе' -> 'доме' is deliberately introduced into
        # STUBBED transcripts. Nothing here assumes the tone spoke Russian.
        expected = tokenize(TEXT)
        spoken = list(expected)
        index = next(i for i, t in enumerate(spoken) if t.casefold() == "городе")
        spoken[index] = "доме"
        fake_words = [
            {"word":word, "start":round(.2 + i * .12, 3),
             "end":round(.29 + i * .12, 3)}
            for i, word in enumerate(spoken)
        ]
        assert fake_words[-1]["end"] < 8, "Synthetic speech timestamps exceed MP3"
        fake_text = " ".join(spoken)

        class FakeIndependent:
            def transcribe(self, _path):
                return fake_text

        def fake_primary(_model_name):
            loaded = object()
            worker.MODEL_CACHE['whisper-smoke'] = loaded
            return loaded

        def fake_secondary():
            # The packaged Mac path must NOT keep Whisper in its Python model
            # cache when constructing the next heavyweight GigaAM instance.
            assert worker.MODEL_CACHE == {}, (
                'Whisper model still cached while GigaAM loads on Mac')
            return FakeIndependent()

        class FakeEvents:
            def inspect(self, *_args, **_kwargs):
                return []

        # Make ONLY heavyweight inference synthetic. Exercise real folder
        # discovery, MP3 probing and decoding, DOCX loading, text alignment,
        # independent verification selection, JSON persistence and Word export.
        with patch.object(worker, "ROOT", isolated_data), \
             patch.object(worker, "MODEL_CACHE", {}), \
             patch.dict(os.environ, {"AQC_SEQUENTIAL_ASR": "1"}), \
             patch("audiobook_qc.desktop.resolve_model", return_value=folder), \
             patch.object(dual_engine, "resolve_secondary_dir", return_value=folder), \
             patch.object(events, "_manifest_verified", return_value=None), \
             patch.object(worker, "load_model", side_effect=fake_primary), \
             patch.object(worker, "transcribe_chunk", return_value=fake_words), \
             patch.object(dual_engine, "load_secondary_model", side_effect=fake_secondary), \
             patch.object(events, "AudioEventDetector", return_value=FakeEvents()):
            pid = create_project(audio, manuscript, part_minutes=20,
                                 verification_mode="maximum")
            worker.model_worker(pid)
            job = worker.load_job(pid)
            assert worker.MODEL_CACHE == {}, (
                "Sequential Mac flow kept a heavy Whisper model after GigaAM")
            if job["status"] != "completed":
                trace = worker.job_dir(pid) / "error.log"
                detail = trace.read_text(encoding="utf-8")[-3500:] if trace.exists() else job.get("message", "")
                raise AssertionError("Two-file project did not complete: " + detail)

            reports = worker.job_dir(pid) / "reports"
            assert job["compact_reports"] is True, "New projects must use compact Word"
            assert job["verification_mode"] == "maximum", "Full verification lost"
            filenames = ("Часть_001.docx", "Полный_отчёт.docx")
            for name in filenames:
                file = reports / name
                assert file.is_file() and file.stat().st_size > 1000, (
                    f"Missing generated Word: {name}")
                word = Document(file)
                assert word.paragraphs and word.tables, (
                    f"Unreadable or empty Word: {name}")

            findings = worker.all_issues(pid)
            real_alignment = [x for x in findings
                              if x.get("expected", "").casefold() == "городе"
                              and x.get("spoken", "").casefold() == "доме"]
            assert real_alignment, ("Alignment lost synthetic spoken-word substitution; " +
                                   repr([(x.get("expected"), x.get("spoken")) for x in findings[:10]]))
            assert any(x.get("dual_checked") for x in real_alignment), (
                "The candidate never passed through the independent verifier")
            main = Document(reports / "Полный_отчёт.docx")
            cells = " ".join(cell.text for table in main.tables
                             for row in table.rows for cell in row.cells)
            assert "городе" in cells and "доме" in cells, (
                "Verified words not present in the father's main Word report")
            bridge = Bridge()
            project = bridge.get_project(pid)
            assert project["status"] == "completed", "GUI cannot read the finished job"

            # Regeneration must not recreate verbose auxiliary journals
            # or rerun ASR. Never let a later code change undo this.
            worker.refresh_reports(pid)
            assert (reports / "Полный_отчёт.docx").stat().st_size > 1000
            assert {p.name for p in reports.glob("*.docx")} == set(filenames), (
                "New project should expose only one part + final Word")
            assert not (reports / "Дополнительно").exists(), (
                "Optional raw signal journals should not clutter father's files")

    print("AUDIOBOOK_QC_DOCX_MP3_END_TO_END_OK", flush=True)
