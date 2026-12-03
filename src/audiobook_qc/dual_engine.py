"""Independent Russian ASR verifier: GigaAM v3 E2E CTC, strictly offline.

A mismatch in Whisper alone is not evidence of a recording error.  GigaAM has
its own acoustic architecture, and is used on *short excerpts* solely to
assess those mismatch candidates. The two models still may share errors.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Callable

from .analysis import (effective_severity, low_value_difference, pronunciation_equivalence,
                       asr_vowel_uncertainty, asr_consonant_uncertainty,
                       asr_name_transcription_uncertainty, asr_vowel_devoicing_uncertainty,
                       asr_cluster_devoicing_uncertainty, close_inflection_candidate,
                       high_impact_word_contrast,
                       chapter_heading_candidate, tokenize, normalize)
from .verification import phrase_in
from .offline import bundled_root, offline_environment

GIGAAM_VERSION = 'v3_e2e_ctc'
GIGAAM_DIRNAME = 'gigaam'
GIGAAM_MODEL = 'v3_e2e_ctc.ckpt'
GIGAAM_TOKENIZER = 'v3_e2e_ctc_tokenizer.model'
HF_COMMON_FILES = ('config.json', 'modeling_gigaam.py', 'tokenizer.model')
HF_FILES = HF_COMMON_FILES + ('pytorch_model.bin',)  # standard Windows/M4 bundle
HF_SAFE_FILES = HF_COMMON_FILES + ('model.safetensors',)  # Intel-only safe bundle
HF_MANIFEST = 'model_manifest.json'
HF_REVISION = 'cec030b4c4f35d928e4a9044a3bdb29ebd499fac'
# Model checksum published by the upstream project's load_model implementation.
GIGAAM_MD5 = '367074d6498f426d960b25f49531cf68'
MAX_DUAL_RECHECKS_PER_PART = 28
# Explicit accuracy/speed tradeoff for NEW jobs. Previously existing projects
# without a mode retain the legacy bounded budget for safe resume.
VERIFICATION_MODES = {'fast': 28, 'thorough': 96, 'maximum': None}


def budget_for_mode(mode: str | None) -> int | None:
    if mode not in VERIFICATION_MODES:
        return MAX_DUAL_RECHECKS_PER_PART
    return VERIFICATION_MODES[mode]

MAX_CLIP_SECONDS = 23.0  # Official transcribe() accepts up to 25 seconds.


def extract_transcription_text(transcription) -> str:
    """Normalize GigaAM's real TranscriptionResult(text=..., words=...) API.

    GigaAM 0.2.x returns a structured result, not a plain str. Never promote a
    finding when the secondary model returned no readable transcription.
    """
    if isinstance(transcription, str):  # test doubles / compatible wrappers
        value = transcription
    else:
        value = getattr(transcription, 'text', None)
    if not isinstance(value, str):
        raise TypeError('GigaAM должна вернуть TranscriptionResult с текстовым полем text')
    return value.strip()


def _repeated_phrase_supported(issue: dict, transcript: str) -> bool:
    """A repeat elsewhere in a 23-second crop is NOT evidence for this issue."""
    words = [normalize(w) for w in tokenize(transcript)]
    first_pass = [normalize(w) for w in tokenize(issue.get('spoken', ''))]
    # Require a substantive repeated four-word anchor present in the candidate
    # itself. Short candidates cannot be corroborated this way.
    if len(first_pass) < 4:
        return False
    for n in (7, 6, 5, 4):
        if len(first_pass) < n:
            continue
        possible = {tuple(first_pass[k:k+n]) for k in range(len(first_pass)-n+1)}
        for i in range(len(words)-2*n+1):
            for j in range(i+n, min(len(words)-n+1, i+n+22)):
                phrase = tuple(words[i:i+n])
                if phrase in possible and phrase == tuple(words[j:j+n]):
                    return True
    return False


def resolve_secondary_dir() -> Path:
    from .worker import ROOT
    roots: list[Path] = []
    if os.environ.get('AUDIOBOOK_QC_MODELS_DIR'):
        roots.append(Path(os.environ['AUDIOBOOK_QC_MODELS_DIR']).expanduser())
    roots += [bundled_root() / 'models', ROOT / 'models']
    for base in roots:
        d = base / GIGAAM_DIRNAME
        has_manifest = (d / HF_MANIFEST).is_file()
        if (has_manifest and any(
                all((d / item).is_file() and (d / item).stat().st_size > 0
                    for item in names)
                for names in (HF_FILES, HF_SAFE_FILES))
                or all((d / item).is_file() and (d / item).stat().st_size > 0
                for item in (GIGAAM_MODEL, GIGAAM_TOKENIZER))):
            return d
    raise FileNotFoundError(
        'Не найдена вторая локальная модель GigaAM v3. Для двухмодельной проверки '
        'папка models/gigaam должна содержать офлайн-файлы второй модели. '
        'Никакие загрузки при анализе не выполняются.'
    )


def check_model_hash(folder: Path) -> None:
    """Fail closed on corrupt weights before invoking an external decoder."""
    if (folder / HF_MANIFEST).is_file():
        manifest = json.loads((folder / HF_MANIFEST).read_text(encoding='utf-8'))
        if manifest.get('revision') != HF_REVISION:
            raise ValueError('Неизвестная ревизия офлайн-модели GigaAM')
        manifest_files = manifest.get('files')
        if not isinstance(manifest_files, dict):
            raise ValueError('Некорректный перечень файлов GigaAM')
        # Exactly one model weight format, never silently accept missing files.
        allowed = (frozenset(HF_FILES), frozenset(HF_SAFE_FILES))
        if frozenset(manifest_files) not in allowed:
            raise ValueError('В манифесте GigaAM нужен один проверенный формат весов')
        for name in manifest_files:
            meta = manifest_files[name]
            f = folder/name
            if (not isinstance(meta, dict) or not f.is_file()
                    or f.stat().st_size != meta.get('size')
                    or not isinstance(meta.get('sha256'), str)):
                raise ValueError(f'Некорректный файл GigaAM: {name}')
            digest = hashlib.sha256()
            with f.open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
            if digest.hexdigest() != meta['sha256']:
                raise ValueError(f'Нарушена целостность модели GigaAM: {name}')
        return
    ckpt = folder / GIGAAM_MODEL
    md5 = hashlib.md5()  # nosec: legacy published checksum only
    with ckpt.open('rb') as fh:
        for data in iter(lambda: fh.read(1024 * 1024), b''):
            md5.update(data)
    if md5.hexdigest() != GIGAAM_MD5:
        raise ValueError('Контрольная сумма модели GigaAM не совпадает с опубликованной.')


def read_16k_pcm_wav(path: str, sample_rate: int = 16000):
    """Read our own FFmpeg-normalized WAV without spawning GigaAM's `ffmpeg`.

    Upstream GigaAM calls an executable literally named `ffmpeg`. Our desktop
    bundle includes imageio-ffmpeg under a platform-specific binary filename;
    on a clean Mac/Windows install `ffmpeg` may not be on PATH. Every verifier
    crop comes from worker.cut_audio and is already 16kHz/mono/PCM16, so use
    Python's wave module instead. This also prevents popping console windows.
    """
    import wave
    import numpy as np
    import torch
    if sample_rate != 16000:
        raise ValueError('GigaAM verifier requires 16 kHz audio')
    with wave.open(str(path), 'rb') as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or wav.getframerate() != 16000:
            raise ValueError('Ожидается локальный PCM WAV 16 kHz, mono, 16 bit')
        buffer = wav.readframes(wav.getnframes())
    # Copy to writable RAM before mapping into Torch; no downloads or external
    # binaries involved. The 23-second bound keeps memory use predictable.
    pcm = np.frombuffer(buffer, dtype='<i2').copy()
    return torch.from_numpy(pcm).float() / 32768.0


def _install_wav_reader() -> None:
    import gigaam.model as upstream_model
    upstream_model.load_audio = read_16k_pcm_wav


def chunked_md5(path: str) -> str:
    """Replace upstream's eager read-all MD5 for multi-hundred-MB checkpoints."""
    digest = hashlib.md5()  # nosec - matching official upstream checksum
    with open(path, 'rb') as fh:
        for piece in iter(lambda: fh.read(1024 * 1024), b''):
            digest.update(piece)
    return digest.hexdigest()


def load_secondary_model(*, validate_hash: bool = True, on_stage=None):
    """Open bundled GigaAM without downloads; optional detailed progress trace.

    Never re-convert the entire HF model via .cpu().float() after loading: the
    CPU default already uses float32, and the conversion can add substantial
    memory pressure on limited GitHub Windows runners.
    """
    stage = on_stage if on_stage is not None else (lambda message: None)
    stage("GigaAM: locating bundled model directory")
    folder = resolve_secondary_dir()
    if validate_hash:
        stage("GigaAM: verifying model checksum")
        check_model_hash(folder)
    offline_environment()
    if (folder/HF_MANIFEST).is_file():
        stage("GigaAM: importing Transformers")
        from transformers import AutoModel
        stage("GigaAM: loading HF model weights (CPU)")
        # Intel preview bundles contain only safetensors weights.  An explicit
        # safe-only flag avoids falling back to vulnerable pickle checkpoints.
        safe_weights = (folder / 'model.safetensors').is_file()
        options = {'use_safetensors': True} if safe_weights else {}
        model = AutoModel.from_pretrained(
            str(folder), trust_remote_code=True, local_files_only=True, **options)
        stage("GigaAM: model weights loaded, switching to evaluation mode")
        # from_pretrained without device_map loads on CPU, float32 by default.
        # Avoid duplicating model weights with a redundant full-model conversion.
        model.eval()
        # The official HF transcriber otherwise invokes an external `ffmpeg`.
        # Our verifier already creates mono/16-kHz PCM WAV, so read it directly.
        import types
        import torch
        def prepare_pcm(self, wav_file):
            wav = read_16k_pcm_wav(str(wav_file)).to(self._device).to(self._dtype)
            return wav.unsqueeze(0), torch.full(
                (1,), wav.shape[-1], dtype=torch.long, device=self._device)
        model.model.prepare_wav = types.MethodType(prepare_pcm, model.model)
        stage("GigaAM: ready for inference")
        return model

    # Legacy compatibility for earlier distributions with the official .ckpt.
    stage("GigaAM: importing legacy GigaAM loader")
    import gigaam
    gigaam.hash_path = chunked_md5
    _install_wav_reader()
    stage("GigaAM: loading legacy checkpoint")
    model = gigaam.load_model(GIGAAM_VERSION, download_root=str(folder),
                              fp16_encoder=False, device='cpu', use_flash=False)
    stage("GigaAM: ready for inference")
    return model


def _reading_supported(issue: dict, phrase: str, transcript: str) -> bool:
    """For isolated words, demand neighboring manuscript context in the crop.

    A common word can occur elsewhere in a 23-second GigaAM response. Without
    context, a match to that word alone is not useful independent evidence.
    Multiword exact phrases are distinctive enough for provisional review.
    """
    words = [normalize(w) for w in tokenize(transcript)]
    needle = [normalize(w) for w in tokenize(phrase)]
    if not needle or not words:
        return False
    before = [normalize(w) for w in tokenize(issue.get('before_anchor', ''))][-2:]
    after = [normalize(w) for w in tokenize(issue.get('after_anchor', ''))][:2]
    if len(needle) >= 2:
        # A phrase can occur elsewhere in the SAME 23-second verification
        # crop. Treating its presence anywhere as independent confirmation
        # creates false narrator errors, especially in repetitive prose.
        # Generated manuscript issues retain up to four context words on both
        # sides. Require an adjacent/nearby two-word anchor whenever present.
        if len(before) < 2 and len(after) < 2:
            # At the very beginning/end of a manuscript there may be no
            # usable book anchor. Long exact phrases remain provisional
            # corroboration; two isolated words are too easy to coincide.
            return len(needle) >= 3 and phrase_in(phrase, transcript)
        for i in range(len(words) - len(needle) + 1):
            if words[i:i+len(needle)] != needle:
                continue
            left_ok = len(before) == 2 and any(
                words[j:j+2] == before and 0 <= i-j-2 <= 4
                for j in range(max(0, i-6), i-1))
            right_start = i + len(needle)
            right_ok = len(after) == 2 and any(
                words[j:j+2] == after and 0 <= j-right_start <= 4
                for j in range(right_start, min(len(words)-1, right_start+5)))
            if left_ok or right_ok:
                return True
        return False
    if len(before) < 2 and len(after) < 2:
        return False
    for i, token in enumerate(words):
        if token != needle[0]:
            continue
        preceding = len(before) == 2 and any(
            words[j:j+2] == before and 0 <= i-j-2 <= 4
            for j in range(max(0,i-6),i-1))
        following = len(after) == 2 and any(
            words[j:j+2] == after and 0 <= j-i-1 <= 4
            for j in range(i+1,min(len(words)-1,i+6)))
        if preceding or following:
            return True
    return False


def classify_independent(issue: dict, second_text: str) -> dict:
    """Promote only independent corroboration; never call a candidate a proven mistake."""
    out = dict(issue)
    if out.get('kind') not in ('replacement', 'omission', 'extra', 'repeat'):
        return out
    # A previous verification may have confirmed this candidate. Never
    # inherit stale proof when a fresh decoder run no longer supports it.
    out.update({'rechecked': True, 'dual_checked': True, 'dual_confirmed': False,
                'verifier': 'GigaAM v3 E2E CTC', 'confidence': 'low'})
    expected, spoken = issue.get('expected', ''), issue.get('spoken', '')
    if issue['kind'] == 'repeat':
        if _repeated_phrase_supported(issue, second_text):
            out.update({'severity': 'high', 'confidence':'medium', 'dual_confirmed':True,
                        'reason':'Две разные модели обнаружили последовательное повторное чтение. '
                                 'Проверьте, предусмотрен ли дубль рукописью.'})
        else:
            out.update({'severity':'review',
                        'reason':'GigaAM не обнаружила устойчивого повтора в коротком фрагменте; '
                                 'предупреждение оставлено в полном журнале.'})
        return out
    # Two text decoders agreeing on a weak vowel or close word ending does
    # not independently prove what vowel the narrator actually pronounced.
    # Preserve the hypothesis for listening, not for automatic rerecording.
    if (issue['kind'] == 'replacement'
            and not high_impact_word_contrast(spoken, expected)
            and (close_inflection_candidate(spoken, expected)
                 or asr_consonant_uncertainty(spoken, expected)
                                           or asr_name_transcription_uncertainty(spoken, expected)
                                           or asr_cluster_devoicing_uncertainty(spoken, expected)
                                           or asr_vowel_devoicing_uncertainty(spoken, expected)
                                           or asr_vowel_uncertainty(spoken, expected)):
        vowel = asr_vowel_uncertainty(spoken, expected)
        consonant = asr_consonant_uncertainty(spoken, expected)
        out.update({'severity':'review', 'dual_confirmed':False,
                    'review_reason':('uncertain_vowel' if vowel else
                                     'uncertain_doubling' if consonant else
                                     'uncertain_name' if asr_name_transcription_uncertainty(spoken, expected)
                                     else 'near_inflection'),
                    'reason':('Похожие гласные могли быть догадкой ASR. '
                              'Фактическое произношение не установлено; при необходимости прослушайте.'
                              if vowel else
                              'Удвоенная согласная может означать другое слово. '
                              'ASR не доказала оговорку; сохранено для прослушивания.'
                              if consonant else
                              'Похожие окончания могут быть ошибкой распознавания или реальной оговоркой. '
                              'При требовании дословности проверьте звук вручную.')})
        return out
    heard_expected = bool(expected.strip()) and _reading_supported(issue, expected, second_text)
    heard_spoken = bool(spoken.strip()) and _reading_supported(issue, spoken, second_text)
    if heard_expected and heard_spoken:
        out['severity'] = 'review'
        out['reason'] = ('Обе формулировки обнаружены в одном фрагменте. Возможно, это самопоправка, '
                         'либо неточное выравнивание; нужна ручная проверка.')
    elif heard_expected:
        out['severity'] = 'review'
        out['reason'] = ('GigaAM распознала фразу из рукописи. Различие с Whisper '
                         'не подтверждено — вероятна ошибка первого распознавания.')
    elif (issue['kind'] == 'omission'
          and (length_of_expected(expected) >= 3
               or bool({normalize(w) for w in tokenize(expected)}
                       & {'не', 'ни', 'нет', 'без'}))
          and omission_supported(issue, second_text)):
        out.update({'severity':'high','confidence':'medium','dual_confirmed':True,
                    'reason':'Вторая модель распознала текст перед пропуском и после него, '
                             'но не обнаружила промежуточную фразу. Обязательно послушайте участок.'})
    elif heard_spoken and issue['kind'] in ('replacement', 'extra') and (effective_severity(issue) == 'high' or
            (issue['kind'] == 'replacement' and len(tokenize(spoken)) == len(tokenize(expected)) == 1
             and not low_value_difference(spoken, expected))):
        out['severity'] = 'high'
        out['confidence'] = 'medium'
        out['dual_confirmed'] = True
        out['reason'] = ('Whisper и независимая модель GigaAM распознали одинаковое '
                         'отличие от текста. Проверьте аудио: обе модели могут ошибаться.')
    else:
        out['severity'] = 'review'
        out['reason'] = ('GigaAM не подтвердила расхождение достаточно уверенно; '
                         'оставлено в полном журнале для выборочной проверки.')
    return out


def length_of_expected(value: str) -> int:
    return len(tokenize(value))


def omission_supported(issue: dict, transcript: str) -> bool:
    """Avoid labelling omissions solely from absence in an ASR hypothesis."""
    before = [normalize(w) for w in tokenize(issue.get('before_anchor', ''))]
    after = [normalize(w) for w in tokenize(issue.get('after_anchor', ''))]
    words = [normalize(w) for w in tokenize(transcript)]
    if len(before) < 3 or len(after) < 3:
        return False
    # Exact 3-word anchors in the correct relative order; not sufficient proof.
    before, after = before[-3:], after[:3]
    before_starts = [i for i in range(len(words)-2) if words[i:i+3] == before]
    after_starts = [i for i in range(len(words)-2) if words[i:i+3] == after]
    missing = [normalize(w) for w in tokenize(issue.get('expected', ''))]
    if not missing:
        return False
    for i in before_starts:
        for j in after_starts:
            if not (i+3 <= j <= i+25):
                continue
            middle = words[i+3:j]
            # Non-adjacent 3-word anchors around a whole other sentence
            # cannot independently confirm a FULL deletion. A few acoustic
            # fillers can be tolerated, but not a substantial middle span.
            if len(middle) > 2:
                continue
            # A recognizer that actually heard even ONE word from the
            # allegedly missing phrase disproves the *whole* omission.
            # Keep partial/disputed omissions as unconfirmed listening notes.
            if set(missing).intersection(middle):
                continue
            return True
    return False


def contains_repeat(transcript: str) -> bool:
    """Find 4+ words repeated shortly afterwards in independent transcription."""
    words = [normalize(w) for w in tokenize(transcript)]
    for size in (6, 5, 4):
        for i in range(len(words)-size*2+1):
            for j in range(i+size, min(len(words)-size+1, i+size+22)):
                if words[i:i+size] == words[j:j+size]:
                    return True
    return False


def verify_with_gigaam(second_model, audio: Path, issues: list[dict], duration: float,
                        cut_audio: Callable, *, decoder=None, should_stop=None,
                        budget: int | None = MAX_DUAL_RECHECKS_PER_PART,
                        cached: dict[str, dict] | None = None,
                        on_result: Callable | None = None) -> list[dict]:
    """Independent, bounded recheck. Does not re-transcribe whole audiobook.

    decoder injected for tests; production calls GigaAM.transcribe(short_wav).
    Unknown / failed checks are never promoted to the Word report.
    """
    result = [dict(issue) for issue in issues]
    # Recheck the highest-value candidates first. Case/number spelling,
    # conventional abbreviations and indistinguishable final consonants
    # should never exhaust the independent model's finite recheck budget.
    # The full set remains in the raw JSON and "Показывать сомнительные".
    def priority(item: dict) -> int | None:
        kind = item.get('kind')
        if kind not in ('replacement', 'omission', 'extra', 'repeat'):
            return None
        expected, spoken = item.get('expected', ''), item.get('spoken', '')
        if kind == 'replacement' and low_value_difference(spoken, expected):
            # Keep raw evidence; do not spend a GigaAM call on the same
            # spoken sequence written with different punctuation/hyphens.
            return None
        a, b = tokenize(expected), tokenize(spoken)
        both = a + b
        has_context = len(tokenize(item.get('before_anchor', ''))) >= 2 or len(tokenize(item.get('after_anchor', ''))) >= 2
        negated = bool({normalize(x) for x in both} & {'не','ни','нет','без'})
        if kind == 'replacement':
            # Meaning-changing words and structural mistakes outrank
            # uncertain Russian endings and chapter labels.
            if high_impact_word_contrast(spoken, expected):
                # Wrong verbal prefix/gender or a changed question is a
                # meaningful single-word candidate, NOT a mere inflection.
                # Still require acoustic corroboration to confirm it.
                return 135 if has_context else 75
            if close_inflection_candidate(spoken, expected):
                return 22
            if (asr_vowel_uncertainty(spoken, expected)
                    or asr_name_transcription_uncertainty(spoken, expected)
                    or asr_cluster_devoicing_uncertainty(spoken, expected)
                    or asr_vowel_devoicing_uncertainty(spoken, expected)
                    or asr_consonant_uncertainty(spoken, expected)):
                return 22
            if chapter_heading_candidate(spoken, expected):
                return 18
            if len(a) == len(b) == 1:
                return (115 if has_context else 75) + (15 if negated else 0)
            return 65 + min(20, len(a)+len(b)) + (18 if negated else 0)
        if kind == 'omission':
            return 90 + min(20, len(a)) + (20 if negated else 0)
        if kind == 'repeat':
            return 85 + min(20, len(b))
        return 55 + min(20, len(b)) + (15 if negated else 0)

    ranked = []
    for i, item in enumerate(result):
        score = priority(item)
        if score is not None:
            item['verification_eligible'] = True
            ranked.append((-score, float(item.get('start', 0)), i))
        else:
            item['verification_eligible'] = False
            item['verification_skip'] = 'formal_variant' if (item.get('kind') == 'replacement' and
                low_value_difference(item.get('spoken', ''), item.get('expected', ''))) else 'not_speech_candidate'
    # Do not starve structural mistakes with many one-word ASR differences:
    # cap the single-word replacement share at about half the budget.
    ranked.sort()
    cap = len(ranked) if budget is None else min(max(0, int(budget)), len(ranked))
    single_limit = max(1, (cap + 1)//2) if cap else 0
    chosen = []
    singles = 0
    for _, _, i in ranked:
        item = result[i]
        single = (item.get('kind') == 'replacement' and
                  len(tokenize(item.get('expected', ''))) == 1 and
                  len(tokenize(item.get('spoken', ''))) == 1)
        if single and singles >= single_limit:
            continue
        chosen.append(i)
        singles += int(single)
        if len(chosen) == cap:
            break
    # Unused capacity may be spent on additional significant substitutions.
    if len(chosen) < cap:
        chosen.extend([i for _, _, i in ranked if i not in chosen][:cap-len(chosen)])
    selected = set(chosen)
    for _, _, i in ranked:
        if i not in selected:
            result[i]['verification_skip'] = 'budget'
    to_verify = sorted(chosen, key=lambda i: float(result[i].get('start', 0)))
    # Persisted per-issue results can be reused after Pause/Resume.
    cached = cached or {}
    # The same 23-second crop can independently assess several differences.
    # Transcribe each 12-second bucket once: maximum mode must not decode 100
    # nearly identical clips for a crowded 20-minute chapter.
    clip_cache: dict[int, str] = {}
    for i in to_verify:
        if should_stop and should_stop():
            break
        issue = result[i]
        previous = cached.get(str(issue.get('id', '')))
        if previous is not None and previous.get('id') == issue.get('id') and previous.get('dual_checked'):
            result[i] = dict(previous)
            result[i]['verification_eligible'] = True
            continue
        midpoint = (float(issue['start']) + float(issue['end'])) / 2
        bucket = max(0, int(midpoint // 12.0))
        start = max(0.0, min(max(0.0,float(duration) - MAX_CLIP_SECONDS), bucket * 12.0 - 5.0))
        end = min(float(duration), start + MAX_CLIP_SECONDS)
        if end <= start + 0.25:
            continue
        try:
            if bucket not in clip_cache:
                with tempfile.TemporaryDirectory(prefix='aqc-dual-') as tmp:
                    clip = Path(tmp) / 'independent.wav'
                    cut_audio(audio, start, end - start, clip)
                    transcription = (decoder(second_model, clip) if decoder
                                     else second_model.transcribe(str(clip)))
                secondary_text = extract_transcription_text(transcription)
                if not secondary_text:
                    raise ValueError('Вторая модель не распознала речь в проверяемом фрагменте')
                clip_cache[bucket] = secondary_text
            result[i] = classify_independent(issue, clip_cache[bucket])
        except Exception as exc:
            # Do not erase evidence or fake independent agreement.
            issue.update({'severity': 'review', 'confidence': 'low',
                          'rechecked': False, 'dual_checked': False,
                          'dual_confirmed': False, 'verification_skip': 'error',
                          'reason': f'Независимая проверка не выполнена ({type(exc).__name__}). '
                                    'Предупреждение сохранено в полном журнале.'})
        if on_result is not None and result[i].get('dual_checked'):
            on_result(result[i])
    return result
