"""Chunked speech recognition, checkpointing, and partial/final report creation."""
from __future__ import annotations
from pathlib import Path
import gc
import json
import hashlib
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import traceback

from .analysis import (compare, tokenize, detect_unscripted_profanity,
                       attach_sentence_context, effective_severity)
from .acoustics import inspect_wav, CLICK_DETECTOR_VERSION
from .report import generate_report
from .book_rules import apply_book_rules, pair_key
from .sleep_guard import MacIdleSleepGuard

CHUNK_SECONDS = 120
OVERLAP_SECONDS = 4.0


def _sequential_asr_enabled() -> bool:
    """Keep Whisper/GigaAM model instances out of RAM simultaneously on M4.

    Cross-platform tests opt in with AQC_SEQUENTIAL_ASR=1. Windows and Linux
    retain their existing eager-loading behaviour by default.
    """
    return os.sys.platform == "darwin" or os.environ.get("AQC_SEQUENTIAL_ASR") == "1"

MODEL_CACHE: dict[str, object] = {}


def app_data_root() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AudiobookQC"
    if os.sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "AudiobookQC"
    return Path.home() / ".local" / "share" / "AudiobookQC"

ROOT = Path(os.environ.get("AUDIOBOOK_QC_DATA_DIR", str(app_data_root())))
ROOT.mkdir(parents=True, exist_ok=True)
STATE_LOCK = threading.RLock()
STOP_FLAGS: dict[str, threading.Event] = {}
ACTIVE: set[str] = set()


def job_dir(pid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", pid):
        raise ValueError("Некорректный идентификатор проекта")
    return ROOT / "projects" / pid


def load_job(pid: str) -> dict:
    with STATE_LOCK:
        with (job_dir(pid) / "job.json").open(encoding="utf-8") as f:
            return json.load(f)


def save_job(job: dict) -> None:
    with STATE_LOCK:
        path = job_dir(job["id"]) / "job.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)


def write_json(path: Path, data):
    # The worker thread and GUI may both save reviews/checkpoints while the
    # narrator is listening. Serialize the whole temporary-write + replace
    # operation: a shared .tmp path must never be written by two threads.
    with STATE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def get_book_rules(pid: str) -> dict:
    data = read_json(job_dir(pid) / 'book_rules.json', {'allowed': []})
    if not isinstance(data, dict) or not isinstance(data.get('allowed'), list):
        return {'allowed': []}
    return data


def remember_book_variant(pid: str, issue_id: str) -> bool:
    """Store only an EXPLICIT choice by this book's listener (not ML training)."""
    with STATE_LOCK:
        selected = next((x for x in all_issues(pid) if x.get('id') == issue_id), None)
        if selected is None or selected.get('kind') != 'replacement':
            raise ValueError('Можно запомнить только подтверждённый вариант замены слов')
        expected, spoken = selected.get('expected', ''), selected.get('spoken','')
        if not expected.strip() or not spoken.strip() or pair_key(expected,spoken).split('\x00')[0] == pair_key(expected,spoken).split('\x00')[1]:
            raise ValueError('Недопустимый вариант для словаря книги')
        data = get_book_rules(pid)
        known = {pair_key(x['expected'],x['spoken']) for x in data['allowed'] if isinstance(x,dict) and 'expected' in x and 'spoken' in x}
        if pair_key(expected,spoken) not in known:
            data['allowed'].append({'expected': expected, 'spoken': spoken})
            write_json(job_dir(pid) / 'book_rules.json', data)
    refresh_reports(pid)
    return True


def clear_book_variants(pid: str) -> bool:
    with STATE_LOCK:
        load_job(pid)
        write_json(job_dir(pid) / 'book_rules.json', {'allowed': []})
    refresh_reports(pid)
    return True


def rule_applied_issues(pid: str, issues: list[dict]) -> list[dict]:
    return apply_book_rules(issues, get_book_rules(pid))


def valid_chunk_checkpoint(data, start: float, end: float) -> bool:
    """Treat local checkpoints as untrusted after an interrupted write.

    An intact JSON file can still contain a truncated/invalid structure. Such
    caches must be recomputed rather than crashing an hours-long resumed job.
    """
    if not isinstance(data, dict) or not isinstance(data.get('words'), list):
        return False
    if not isinstance(data.get('acoustic', []), list):
        return False
    try:
        if not (math.isfinite(float(data.get('start'))) and
                math.isfinite(float(data.get('end')))):
            return False
        if abs(float(data['start']) - start) > .01 or abs(float(data['end']) - end) > .01:
            return False
        words = data['words']
        if len(words) > 50_000 or len(data.get('acoustic', [])) > 50_000:
            return False
        if not all(isinstance(event, dict) for event in data.get('acoustic', [])):
            return False
        for word in words:
            if (not isinstance(word, dict) or not isinstance(word.get('word'), str)
                    or not word['word'].strip()):
                return False
            word_start, word_end = float(word.get('start')), float(word.get('end'))
            if not (math.isfinite(word_start) and math.isfinite(word_end)
                    and word_start >= 0 and word_end >= word_start):
                return False
            # Timestamps from the overlapping ASR window may extend slightly
            # outside this chunk, but never many minutes away.
            if word_start < max(0.0, start - OVERLAP_SECONDS - 5) or word_end > end + OVERLAP_SECONDS + 5:
                return False
        return True
    except (ValueError, TypeError, OverflowError):
        return False


def quiet_subprocess_kwargs() -> dict:
    """Prevent FFmpeg from flashing a console window on Windows."""
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if os.name == "nt" else {}


def get_ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def audio_duration(filepath: Path) -> float:
    proc = subprocess.run([get_ffmpeg(), "-hide_banner", "-i", str(filepath)],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                          **quiet_subprocess_kwargs())
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr)
    if not m:
        raise ValueError("Не удалось определить продолжительность аудио. Проверьте файл и формат.")
    return int(m.group(1))*3600 + int(m.group(2))*60 + float(m.group(3))


def source_text(path: Path) -> str:
    if path.suffix.lower() == ".txt":
        content = path.read_bytes()
        for enc in ("utf-8-sig", "utf-16", "cp1251"):
            try:
                return content.decode(enc)
            except UnicodeDecodeError:
                pass
        raise ValueError("Не удалось прочитать кодировку текстового файла")
    if path.suffix.lower() == ".docx":
        from docx import Document
        doc = Document(str(path))
        # Preserve interleaved paragraphs and tables in the order they occur.
        # Appending all tables at the end would scramble some manuscripts.
        paragraphs = []
        for element in doc.iter_inner_content():
            if hasattr(element, "rows"):
                for row in element.rows:
                    for cell in row.cells:
                        if cell.text.strip():
                            paragraphs.append(cell.text)
            elif element.text.strip():
                paragraphs.append(element.text)
        return "\n".join(paragraphs)
    raise ValueError("Текст должен быть DOCX или TXT")


def cut_audio(audio: Path, start: float, seconds: float, out: Path, *,
              sample_rate: int = 16000, channels: int = 1):
    """16kHz mono for ASR; 48kHz stereo for sound defects. Offline only."""
    if sample_rate not in (16000, 48000) or channels not in (1, 2):
        raise ValueError("Недопустимая частота или число каналов WAV")
    cmd = [get_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-ss", str(start),
           "-i", str(audio), "-t", str(seconds), "-vn", "-ar", str(sample_rate),
           "-ac", str(channels), "-c:a", "pcm_s16le", str(out)]
    process = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
                             **quiet_subprocess_kwargs())
    if process.returncode:
        raise RuntimeError("FFmpeg: " + process.stderr.decode("utf-8", "replace")[-700:])


def load_model(name: str):
    if name in MODEL_CACHE:
        return MODEL_CACHE[name]
    from faster_whisper import WhisperModel
    from .offline import resolve_model, offline_environment
    offline_environment()
    model_path = resolve_model(name)  # Local files only: never contacts Hugging Face.
    MODEL_CACHE.clear()
    import gc
    gc.collect()
    model = WhisperModel(str(model_path), device="cpu", compute_type="int8",
                         local_files_only=True)
    MODEL_CACHE[name] = model
    return model


def transcribe_chunk(model, wav: Path, offset: float, start: float, end: float) -> list[dict]:
    segments, info = model.transcribe(str(wav), language="ru", beam_size=5,
                                       word_timestamps=True, vad_filter=True,
                                       condition_on_previous_text=False)
    result = []
    for seg in segments:
        for w in (seg.words or []):
            raw = w.word.strip()
            if not raw:
                continue
            # Tokenise Whisper's punctuation-attached words consistently with source text.
            tokens = tokenize(raw)
            if not tokens:
                continue
            s = float(w.start if w.start is not None else seg.start) + offset
            e = float(w.end if w.end is not None else seg.end) + offset
            if not start <= (s+e)/2 < end:
                continue
            for token in tokens:
                result.append({"word": token, "start":round(s, 2), "end":round(e, 2)})
    return result



def count_high_priority(issues: list[dict], report_policy: str | None) -> int:
    """Count verified high-priority findings without leaking None into sum().

    In dual-model mode an unchecked speech disagreement may have
    severity='high' but no dual_confirmed key at all.  A chained ``and/or``
    expression can evaluate to None; summing those results crashed the job
    after its first processed part (TypeError: int + NoneType).
    """
    speech_kinds = frozenset(('replacement', 'omission', 'extra', 'repeat'))
    count = 0
    for issue in issues:
        if issue.get('project_variant_allowed'):
            continue
        if report_policy == 'dual-gigaam':
            # Verified dual-mode projects use the calibrated report ranking.
            if effective_severity(issue) != 'high':
                continue
            if (issue.get('kind') in speech_kinds
                    and issue.get('dual_confirmed') is not True):
                continue
        else:
            # Preserve the legacy, no-second-model counter contract.
            # Real user-facing dual-mode counts still come from the UI.
            if issue.get('severity') != 'high':
                continue
        count += 1
    return count


def model_worker(pid: str):
    stop_flag = STOP_FLAGS.setdefault(pid, threading.Event())
    sleep_guard = MacIdleSleepGuard()
    try:
        # Keep the Mac running during ALL stages, including model loading,
        # Word export and GigaAM verification. The display is free to sleep.
        # If macOS refuses the assertion, fail visibly instead of spending
        # an unattended night in an unprotected state.
        sleep_guard.acquire()
        job = load_job(pid)
        job["status"] = "model_loading"
        job["message"] = "Загрузка встроенной локальной модели (интернет не используется)..."
        save_job(job)
        pending = any(p["status"] != "done" for p in job["parts"])
        sequential_asr = _sequential_asr_enabled() and job.get('report_policy') == 'dual-gigaam'
        model = load_model(job["model"]) if pending else None
        # A genuinely independent decoder is mandatory for a dual-model job.
        # Never fall back silently to two passes of Whisper.
        verifier = None
        if pending and job.get('report_policy') == 'dual-gigaam' and not sequential_asr:
            from .dual_engine import load_secondary_model
            job['message'] = 'Загрузка второй локальной модели GigaAM…'
            save_job(job)
            verifier = load_secondary_model()
        raw_manuscript = source_text(job_dir(pid) / "inputs" / job["text_stored"])
        doc = tokenize(raw_manuscript)
        quality_on = job.get('quality_mode') == 'extended-v1'
        detector = None
        glossary = {}
        if quality_on and pending:
            from .events import AudioEventDetector
            from .linguistics import glossary_lines, auto_accented_targets
            glossary_file = job_dir(pid) / 'inputs' / 'glossary.txt'
            glossary = glossary_lines(glossary_file.read_text(encoding='utf-8') if glossary_file.exists() else '')
            # The narrator need not maintain a custom stress dictionary:
            # use explicit accents and ё already present in the manuscript.
            # Unmarked е is NOT blindly converted to ё.
            for form, entry in auto_accented_targets(raw_manuscript).items():
                if form not in glossary or glossary[form].get('accent') is None:
                    glossary[form] = entry
            job['message'] = 'Загрузка локальной модели звуковых событий…'
            save_job(job)
            detector = AudioEventDetector()
        if len(doc) < 20:
            raise ValueError("В исходном тексте слишком мало слов для достоверного сравнения")
        audio = job_dir(pid) / "inputs" / job["audio_stored"]
        cursor = int(job.get("cursor", 0))
        for part in job["parts"]:
            if part["status"] == "done":
                # A power loss can happen after the part metadata was committed.
                # Rebuild any missing report from the already saved findings.
                part_file = job_dir(pid) / "parts" / f"part-{part['index']:03d}.json"
                report_file = job_dir(pid) / "reports" / f"Часть_{part['index']:03d}.docx"
                if not part_file.exists():
                    raise RuntimeError(f"Нет контрольных данных части {part['index']}; нужна диагностика проекта")
                extended_file = job_dir(pid) / "reports" / "Дополнительно" / f"Часть_{part['index']:03d}.docx"
                if not report_file.exists() or (not job.get('compact_reports') and not extended_file.exists()):
                    issues = read_json(part_file, {}).get("issues", [])
                    visible = rule_applied_issues(pid, issues) + _manual_for_part(
                        pid, part['start'], part['end'],
                        part['index'] == len(job['parts']))
                    reviews = read_json(job_dir(pid) / "reviews.json", {})
                    if not report_file.exists():
                        generate_report(report_file, job, visible, part["start"], part["end"],
                                        reviews=reviews, scope='essential')
                    if not job.get('compact_reports') and not extended_file.exists():
                        generate_report(extended_file, job, visible, part["start"], part["end"],
                                        reviews=reviews, scope='full')
                continue
            if stop_flag.is_set():
                job["status"] = "paused"
                job["message"] = "Остановлено между фрагментами. Можно продолжить."
                save_job(job)
                return
            part["status"] = "working"
            job["status"] = "running"
            if model is None:
                # Sequential Mac mode releases Whisper before GigaAM; reload it
                # for the next chunked 20-minute part, not after every crop.
                job['message'] = 'Подготовка локальной модели Whisper для следующей части…'
                save_job(job)
                model = load_model(job['model'])
            save_job(job)
            part_words = []
            part_acoustic = []
            pos = part["start"]
            idx = 0
            while pos < part["end"] - 0.01:
                finish = min(part["end"], pos + CHUNK_SECONDS)
                chunk_path = job_dir(pid) / "chunks" / f"p{part['index']:03d}_c{idx:03d}.json"
                chunk_data = None
                if chunk_path.exists():
                    try:
                        cached = read_json(chunk_path)
                        if valid_chunk_checkpoint(cached, pos, finish):
                            chunk_data = cached
                    except (ValueError, TypeError, OSError):
                        pass  # Damaged or partial checkpoint: decode it again.
                if chunk_data is None:
                    if stop_flag.is_set():
                        job["status"] = "paused"
                        part["status"] = "pending"
                        job["message"] = "Остановлено; готовые фрагменты сохранены."
                        save_job(job)
                        return
                    with tempfile.TemporaryDirectory(prefix="aqc-") as temp:
                        temp_file = Path(temp) / "speech.wav"
                        decode_start = max(0, pos - OVERLAP_SECONDS)
                        decode_end = min(job["duration"], finish + OVERLAP_SECONDS)
                        cut_audio(audio, decode_start, decode_end-decode_start, temp_file)
                        words = transcribe_chunk(model, temp_file, decode_start, pos, finish)
                        # Preserve transient detail: ASR's 16kHz mono WAV is
                        # inadequate for low-level mouth clicks or edit pops.
                        # The second decode is local 48kHz PCM with bounded RAM.
                        # Speech recognition still uses its original 16kHz file.
                        if quality_on:
                            quality_file = Path(temp) / "acoustic-48k.wav"
                            cut_audio(audio, decode_start, decode_end-decode_start,
                                      quality_file, sample_rate=48000, channels=2)
                            acoustic = inspect_wav(quality_file, decode_start, pos, finish)
                        else:
                            acoustic = inspect_wav(temp_file, decode_start, pos, finish)
                        if quality_on:
                            from .linguistics import acoustic_stress_candidates, intonation_candidates
                            acoustic.extend(detector.inspect(temp_file, decode_start, pos, finish))
                            acoustic.extend(acoustic_stress_candidates(temp_file, decode_start, pos, finish,
                                                                       words, glossary, manuscript=raw_manuscript))
                            acoustic.extend(intonation_candidates(temp_file, decode_start, pos, finish, words, raw_manuscript))
                    chunk_data = {"start":pos,"end":finish,"words":words, "acoustic":acoustic,
                                  "click_detector_version":CLICK_DETECTOR_VERSION if quality_on else 1}
                    write_json(chunk_path, chunk_data)
                # A partially completed project may have cached the OLD
                # threshold-only click results. Refresh ONLY clicks from
                # original audio without re-running Whisper/GigaAM.
                if (quality_on and audio.is_file()
                        and chunk_data.get("click_detector_version") != CLICK_DETECTOR_VERSION):
                    with tempfile.TemporaryDirectory(prefix="aqc-click-") as temp:
                        quality_file = Path(temp) / "acoustic-48k.wav"
                        decode_start = max(0, pos - OVERLAP_SECONDS)
                        decode_end = min(job["duration"], finish + OVERLAP_SECONDS)
                        cut_audio(audio, decode_start, decode_end-decode_start,
                                  quality_file, sample_rate=48000, channels=2)
                        new_clicks = inspect_wav(
                            quality_file, decode_start, pos, finish, click_only=True)
                    chunk_data["acoustic"] = [
                        x for x in chunk_data.get("acoustic", [])
                        if x.get("kind") != "click"] + new_clicks
                    chunk_data["click_detector_version"] = CLICK_DETECTOR_VERSION
                    write_json(chunk_path, chunk_data)
                part_words.extend(chunk_data["words"])
                part_acoustic.extend(chunk_data.get("acoustic", []))
                pos = finish
                idx += 1
                job["processed_seconds"] = max(job.get("processed_seconds", 0), finish)
                job["message"] = f"Анализ: {part['index']}-я часть из {len(job['parts'])} · {int(finish/60)} мин"
                save_job(job)
            # Part completed: emit its report IMMEDIATELY, no waiting for other parts.
            previous = read_json(job_dir(pid) / "parts" / f"part-{part['index']-1:03d}.json", {}) if part["index"] > 1 else {}
            issues, new_cursor, alignment = compare(
                doc, part_words, cursor, previous.get("tail_words", []),
                part_start=part['start'], part_end=part['end'], total_duration=job['duration'],
                is_final_part=(part['index'] == len(job['parts'])))
            attach_sentence_context(raw_manuscript, issues)
            if quality_on:
                from .linguistics import annotate_term_issues
                annotate_term_issues(issues, raw_manuscript, glossary)
            if not part_words:
                for issue in issues:
                    if issue["kind"] == "uncertain":
                        issue["start"], issue["end"] = part["start"], part["end"]
                        issue["id"] = hashlib.sha256(
                            f"empty|{part['index']}|{part['start']}".encode()).hexdigest()[:14]
            # Verify important textual disagreements on a different audio crop.
            # This deliberately favours fewer false alarms over a large noisy list.
            if job.get('report_policy') == 'dual-gigaam':
                from .dual_engine import verify_with_gigaam, budget_for_mode, load_secondary_model
                if sequential_asr:
                    # No other project can run concurrently in this process.
                    # Drop ALL references held by the Whisper cache BEFORE
                    # constructing GigaAM's PyTorch weight tensors. macOS
                    # allocators can still retain arenas; this prevents the
                    # obvious double-live-model peak, not a RAM guarantee.
                    MODEL_CACHE.clear()
                    model = None
                    gc.collect()
                    job['message'] = 'Подготовка второй модели GigaAM (экономия памяти Mac)…'
                    save_job(job)
                    verifier = load_secondary_model()
                # The per-candidate cache makes long Maximum verification safe
                # to pause/resume without paying the same GigaAM work again.
                verify_mode = job.get('verification_mode', 'fast')
                signature = hashlib.sha256(json.dumps(
                    [(x.get('id'),x.get('expected'),x.get('spoken')) for x in issues],
                    ensure_ascii=False).encode()).hexdigest()
                verify_path = job_dir(pid) / 'parts' / f'verify-{part["index"]:03d}.json'
                try:
                    saved_verify = read_json(verify_path, {})
                    if not isinstance(saved_verify, dict) or not isinstance(saved_verify.get('entries', {}), dict):
                        saved_verify = {}
                except (ValueError, OSError, TypeError):
                    saved_verify = {}
                if saved_verify.get('signature') != signature or saved_verify.get('mode') != verify_mode:
                    saved_verify = {'signature': signature, 'mode': verify_mode, 'entries': {}}
                def on_result(item):
                    saved_verify['entries'][item['id']] = item
                    write_json(verify_path, saved_verify)
                try:
                    issues = verify_with_gigaam(verifier, audio, issues, job['duration'],
                        cut_audio, should_stop=stop_flag.is_set,
                        budget=budget_for_mode(verify_mode),
                        cached=saved_verify['entries'], on_result=on_result)
                finally:
                    if sequential_asr:
                        # Each part has persisted transcript checkpoints;
                        # release this heavy model before loading Whisper next.
                        verifier = None
                        gc.collect()
            else:
                from .verification import recheck_issues
                issues = recheck_issues(model, audio, issues, job['duration'], cut_audio,
                                        should_stop=stop_flag.is_set)
            if stop_flag.is_set():
                job["status"] = "paused"
                part["status"] = "pending"
                job["message"] = "Остановлено перед созданием отчёта. Распознанные фрагменты сохранены."
                save_job(job)
                return
            issues.extend(part_acoustic)
            issues.extend(detect_unscripted_profanity(doc, part_words))
            issues.sort(key=lambda i: (i["start"], i["kind"]))
            for issue in issues:
                issue["part"] = part["index"]
            part_file = job_dir(pid) / "parts" / f"part-{part['index']:03d}.json"
            write_json(part_file, {"issues":issues,"alignment":alignment,"tail_words":part_words[-50:],
                                   "cursor_after":new_cursor, "token_count":len(part_words)})
            reviews = read_json(job_dir(pid) / "reviews.json", {})
            report_path = job_dir(pid) / "reports" / f"Часть_{part['index']:03d}.docx"
            visible = rule_applied_issues(pid, issues) + _manual_for_part(pid, part['start'], part['end'],
                                                    part['index'] == len(job['parts']))
            generate_report(report_path, job, visible, part["start"], part["end"],
                            reviews=reviews, scope='essential')
            if not job.get('compact_reports'):
                generate_report(job_dir(pid) / "reports" / "Дополнительно" /
                                f"Часть_{part['index']:03d}.docx", job, visible,
                                part["start"], part["end"], reviews=reviews, scope='full')
            cursor = new_cursor
            job["cursor"] = cursor
            part["status"] = "done"
            part["issue_count"] = len(issues)
            part["high_count"] = count_high_priority(issues, job.get('report_policy'))
            part["alignment"] = alignment
            part['independent_eligible'] = sum(bool(i.get('verification_eligible')) for i in issues)
            part['independent_checked'] = sum(bool(i.get('dual_checked')) for i in issues)
            part['independent_deferred'] = sum(i.get('verification_skip') == 'budget' for i in issues)
            job["message"] = f"Отчёт для части {part['index']} готов и доступен для скачивания"
            save_job(job)
        all_issues = []
        for part in job["parts"]:
            all_issues.extend(read_json(job_dir(pid) / "parts" / f"part-{part['index']:03d}.json", {}).get("issues",[]))
        all_issues.extend(manual_issues(pid))
        final_issues = rule_applied_issues(pid, all_issues)
        final_reviews = read_json(job_dir(pid) / "reviews.json", {})
        generate_report(job_dir(pid) / "reports" / "Полный_отчёт.docx", job,
                        final_issues, 0, job["duration"], final=True,
                        reviews=final_reviews, scope='essential')
        if not job.get('compact_reports'):
            generate_report(job_dir(pid) / "reports" / "Дополнительно" / "Полный_журнал.docx", job,
                            final_issues, 0, job["duration"], final=True,
                            reviews=final_reviews, scope='full')
        job["status"] = "completed"
        job["processed_seconds"] = job["duration"]
        job["message"] = "Все части обработаны. Полный отчёт готов."
        save_job(job)
    except Exception as ex:
        job = load_job(pid)
        job["status"] = "error"
        job["message"] = f"Ошибка: {type(ex).__name__}: {ex}"
        (job_dir(pid) / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
        save_job(job)
    finally:
        try:
            # Release on completion, pause, failure or aborted model load.
            # The assertion belongs to the Python process; macOS also
            # drops it automatically if the entire app is force-quit.
            sleep_guard.release()
        finally:
            if _sequential_asr_enabled():
                # A paused, completed or failed Mac job must not keep multi-GB
                # model instances resident while the GUI stays open.
                MODEL_CACHE.clear()
                model = None
                verifier = None
                gc.collect()
            with STATE_LOCK:
                ACTIVE.discard(pid)


def start(pid: str):
    with STATE_LOCK:
        if pid in ACTIVE:
            return
        if ACTIVE:
            raise ValueError("Уже проверяется другая книга. Дождитесь окончания или приостановите её.")
        job = load_job(pid)
        if job["status"] == "completed":
            return
        ACTIVE.add(pid)
        STOP_FLAGS[pid] = threading.Event()
    thread = threading.Thread(target=model_worker, args=(pid,), daemon=True, name=f"job-{pid[:8]}")
    try:
        thread.start()
    except BaseException:
        # Failure creating the native thread must never reserve ACTIVE forever:
        # otherwise every later project is erroneously blocked as 'busy'.
        with STATE_LOCK:
            ACTIVE.discard(pid)
            STOP_FLAGS.pop(pid, None)
        raise


def pause(pid: str):
    STOP_FLAGS.setdefault(pid, threading.Event()).set()
    job = load_job(pid)
    if job["status"] in ("running", "model_loading"):
        job["status"] = "pausing"
        job["message"] = "Остановка после текущего фрагмента..."
        save_job(job)



def manual_issues(pid: str) -> list[dict]:
    """Locally saved listener-confirmed missed errors. Never uploaded."""
    found = read_json(job_dir(pid) / "manual_findings.json", [])
    if not isinstance(found, list):
        raise ValueError('Некорректный файл пользовательских замечаний')
    return found


def add_manual_finding(pid: str, position, spoken: str, expected: str) -> dict:
    """Add an error found by a human, preserving the original ASR evidence.

    This is explicit human feedback, not AI training or model confirmation.
    Reopening a project or updating the application preserves this file.
    """
    import uuid
    job = load_job(pid)
    try:
        t = float(position)
    except (TypeError, ValueError):
        raise ValueError('Неверное время ошибки') from None
    if not math.isfinite(t) or t < 0 or t > float(job['duration']):
        raise ValueError('Таймкод должен находиться внутри аудиозаписи')
    if not isinstance(spoken, str) or not isinstance(expected, str):
        raise ValueError('Заполни оба варианта текста')
    spoken, expected = spoken.strip(), expected.strip()
    # A manually confirmed missing paragraph can be longer than a short
    # ASR fragment. Never force the narrator to silently clip the original
    # manuscript before adding a correction; the Word renderer already
    # moves long passages to its fully preserved appendix.
    if not (1 <= len(spoken) <= 4000 and 1 <= len(expected) <= 4000):
        raise ValueError('Укажи услышанный и правильный текст (не более 4000 символов в каждом поле)')
    item = {
        'id': 'manual-' + uuid.uuid4().hex[:16],
        'kind': 'manual', 'severity': 'high', 'confidence': 'human',
        'start': round(t, 2), 'end': round(t, 2),
        'spoken': spoken, 'expected': expected,
        'human_confirmed': True,
        'reason': 'Добавлено слушателем вручную: программа пропустила это замечание.',
    }
    with STATE_LOCK:
        current = manual_issues(pid)
        for old in current:
            if (abs(float(old.get('start', -1000)) - t) < 1 and
                    old.get('spoken') == spoken and old.get('expected') == expected):
                return old
        current.append(item)
        write_json(job_dir(pid) / 'manual_findings.json', current)
    refresh_reports(pid)
    return item


def _manual_for_part(pid: str, start: float, end: float, is_last: bool = False) -> list[dict]:
    return [dict(i) for i in manual_issues(pid) if
            start <= float(i['start']) < end or
            (is_last and float(i['start']) == end)]


def all_issues(pid: str) -> list[dict]:
    result = []
    job = load_job(pid)
    for part in job["parts"]:
        f = job_dir(pid) / "parts" / f"part-{part['index']:03d}.json"
        result.extend(read_json(f, {}).get("issues", []))
    result.extend(manual_issues(pid))
    return sorted(rule_applied_issues(pid, result), key=lambda x: (float(x.get('start', 0)), x.get('id', '')))


def rescan_clicks(pid: str) -> dict:
    """Recheck clicks in an EXISTING completed project without Whisper/GigaAM.

    Reads ONLY the original private audio saved under the project and reuses
    all textual findings. This is safe across upgrades: previous click
    candidates are replaced by new signal-based candidates; human-reviewed
    non-click issues are untouched. A 3-hour audiobook is scanned in 120s
    chunks, with no hour-long PCM allocation.
    """
    with STATE_LOCK:
        job = load_job(pid)
        if pid in ACTIVE or job.get('status') != 'completed':
            raise RuntimeError('Обновить поиск щелчков можно после завершения проверки книги.')
        audio = job_dir(pid) / 'inputs' / job['audio_stored']
        if not audio.is_file():
            raise FileNotFoundError('Не найдена сохранённая аудиозапись проекта')
        ACTIVE.add(pid)
    discovered = 0
    try:
        job['click_rescan_status'] = 'running'
        job['message'] = 'Повторный поиск щелчков: читаем оригинальный звук без распознавания речи.'
        save_job(job)
        for part in job['parts']:
            if part.get('status') != 'done':
                continue
            part_file = job_dir(pid) / 'parts' / f"part-{part['index']:03d}.json"
            data = read_json(part_file)
            if not isinstance(data, dict) or not isinstance(data.get('issues'), list):
                raise ValueError(f"Нет сохранённых результатов части {part['index']}")
            new_clicks = []
            cursor = float(part['start'])
            idx = 0
            while cursor < float(part['end']) - .01:
                finish = min(float(part['end']), cursor + CHUNK_SECONDS)
                decode_start = max(0.0, cursor - OVERLAP_SECONDS)
                decode_end = min(float(job['duration']), finish + OVERLAP_SECONDS)
                with tempfile.TemporaryDirectory(prefix='aqc-click-rescan-') as td:
                    wav = Path(td) / 'quality-48k.wav'
                    cut_audio(audio, decode_start, decode_end-decode_start,
                              wav, sample_rate=48000, channels=2)
                    chunk_clicks = inspect_wav(
                        wav, decode_start, cursor, finish, click_only=True)
                    new_clicks.extend(chunk_clicks)
                chunk_file = job_dir(pid) / 'chunks' / f"p{part['index']:03d}_c{idx:03d}.json"
                # Interrupted older versions may leave truncated checkpoint
                # JSON. Rescan only needs the original saved audio and finished
                # part result; a broken optional chunk cache is not fatal.
                try:
                    cached = read_json(chunk_file)
                except (OSError, ValueError, TypeError):
                    cached = None
                if isinstance(cached, dict) and isinstance(cached.get('acoustic'), list):
                    cached['acoustic'] = [
                        x for x in cached['acoustic'] if x.get('kind') != 'click'
                    ] + chunk_clicks
                    cached['click_detector_version'] = CLICK_DETECTOR_VERSION
                    write_json(chunk_file, cached)
                cursor = finish
                idx += 1
                job['message'] = f'Поиск щелчков: {int(cursor//60)} из {int(job["duration"]//60)} минут.'
                save_job(job)
            # Preserve a listener's earlier verdict if the new detector
            # localizes the SAME transient within 90 ms. Never use a broad
            # text-level heuristic to migrate audio decisions.
            reviews_path = job_dir(pid) / 'reviews.json'
            reviews = read_json(reviews_path, {}) or {}
            old_clicks = [x for x in data['issues'] if x.get('kind') == 'click']
            inherited = False
            for click in new_clicks:
                matches = [old for old in old_clicks
                           if abs(float(old.get('start', -1000))
                                  - float(click['start'])) <= .09
                           and reviews.get(old.get('id')) in ('fixed', 'false')]
                if len(matches) == 1 and click['id'] not in reviews:
                    reviews[click['id']] = reviews[matches[0]['id']]
                    inherited = True
            if inherited:
                write_json(reviews_path, reviews)
            issues = [x for x in data['issues'] if x.get('kind') != 'click'] + new_clicks
            issues.sort(key=lambda i: (float(i.get('start', 0)), i.get('kind', '')))
            data['issues'] = issues
            write_json(part_file, data)
            part['issue_count'] = len(issues)
            discovered += len(new_clicks)
        job['click_detector_version'] = CLICK_DETECTOR_VERSION
        job['click_rescan_status'] = 'done'
        job['click_candidate_count'] = discovered
        from .click_review import select_editorial_clicks
        visible, quality = select_editorial_clicks(all_issues(pid))
        job['message'] = (
            f'Акустическая проверка завершена. Отобрано для прослушивания: '
            f'{len(visible)}; необработанных сигналов: {discovered}.'
            + (' Слишком много речевых импульсов — они не выданы за щелчки.'
               if quality['unreliable'] else ''))
        save_job(job)
        refresh_reports(pid)
        return {'click_candidates': discovered, 'message': job['message']}
    except Exception as exc:
        job['click_rescan_status'] = 'error'
        job['message'] = 'Ошибка повторной проверки щелчков: ' + str(exc)
        save_job(job)
        raise
    finally:
        with STATE_LOCK:
            ACTIVE.discard(pid)


REPORT_FILTER_VERSION = 6


def ensure_report_filter_current(pid: str) -> bool:
    """Upgrade older exported Word files when a completed project is opened.

    An old Beta 7 report may already exist on disk with thousands of
    unverified acoustic transients. Rebuild the saved reports from project
    JSON with the NEW editorial filter, WITHOUT redoing ASR or touching
    original private audio. This runs on the user's existing download/open
    action only once. Atomic report writes prevent partial DOCX files.
    """
    with STATE_LOCK:
        job = load_job(pid)
        if int(job.get('report_filter_version', 0)) >= REPORT_FILTER_VERSION:
            return False
        if job.get('status') != 'completed':
            return False
        # Older/incomplete projects may have an already-exported Word but
        # lack reliable audio duration metadata. Never break downloading that
        # existing Word just because automatic report migration cannot run.
        # A complete project still upgrades in place without re-running ASR.
        try:
            duration = float(job.get('duration'))
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(duration) or duration <= 0:
            return False
        refresh_reports(pid)
        job = load_job(pid)
        job['report_filter_version'] = REPORT_FILTER_VERSION
        save_job(job)
        return True


def refresh_reports(pid: str):
    job = load_job(pid)
    reviews = read_json(job_dir(pid) / "reviews.json", {})
    for part in job["parts"]:
        if part["status"] != "done":
            continue
        issues = read_json(job_dir(pid) / "parts" / f"part-{part['index']:03d}.json", {}).get("issues",[])
        visible = rule_applied_issues(pid, issues) + _manual_for_part(
            pid, part['start'], part['end'], part['index'] == len(job['parts']))
        generate_report(job_dir(pid) / "reports" / f"Часть_{part['index']:03d}.docx",
                        job, visible, part["start"], part["end"],
                        reviews=reviews, scope='essential')
        if not job.get('compact_reports'):
            generate_report(job_dir(pid) / "reports" / "Дополнительно" /
                            f"Часть_{part['index']:03d}.docx", job, visible,
                            part["start"], part["end"], reviews=reviews, scope='full')
    if job["status"] == "completed":
        visible = all_issues(pid)
        generate_report(job_dir(pid) / "reports" / "Полный_отчёт.docx",
                        job, visible, 0, job["duration"], final=True,
                        reviews=reviews, scope='essential')
        if not job.get('compact_reports'):
            generate_report(job_dir(pid) / "reports" / "Дополнительно" / "Полный_журнал.docx",
                            job, visible, 0, job["duration"], final=True,
                            reviews=reviews, scope='full')
