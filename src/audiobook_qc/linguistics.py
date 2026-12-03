"""Russian proper-name, pronunciation and intonation REVIEW aids.

No orthographic ASR identifies lexical stress. Acoustic stress is intrinsically
ambiguous: candidates from this module are *never* high-certainty errors.
"""
from __future__ import annotations
import hashlib
import re
import unicodedata

VOWELS = 'аеёиоуыэюя'
TOKEN = re.compile(r'[а-яёА-ЯЁ\u0301+]+')

# Very short, deliberately conservative homograph set. These are NOT errors:
# the spelling alone cannot tell which lexical stress the narrator used.
# Only put possible stress-bearing alternatives into the optional Word log.
AMBIGUOUS_STRESS = {
    'замок': ('за́мок', 'замо́к'),
    'замки': ('за́мки', 'замки́'),
    'мука': ('му́ка', 'мука́'),
    'муки': ('му́ки', 'муки́'),
    'атлас': ('а́тлас', 'атла́с'),
    'орган': ('о́рган', 'орга́н'),
    'белки': ('бе́лки', 'белки́'),
    'стрелки': ('стре́лки', 'стрелки́'),
    'кружки': ('кру́жки', 'кружки́'),
    'полки': ('по́лки', 'полки́'),
    'стоит': ('сто́ит', 'стои́т'),
    'начала': ('на́чала', 'начала́'),
    'плачу': ('пла́чу', 'плачу́'),
    'пили': ('пи́ли', 'пили́'),
    'вести': ('ве́сти', 'вести́'),
}


def clean(word):
    return unicodedata.normalize('NFC', word).casefold().replace('\u0301','').replace('+','').replace('ё','е')


def _stress_vowel_index(raw: str, *, auto_yo: bool = False) -> int | None:
    """Parse combining acute (+ after vowel, or + immediately before vowel).

    Never infer stress from the shape of an unaccented ordinary word.
    A single ё is intrinsically stressed; contradictions must abstain.
    """
    raw = unicodedata.normalize('NFC', raw).casefold()
    vowel_positions = [i for i, char in enumerate(raw) if char in VOWELS]
    if len(vowel_positions) < 1:
        return None
    explicit = set()
    for syllable, i in enumerate(vowel_positions):
        if i + 1 < len(raw) and raw[i+1] == '\u0301':
            explicit.add(syllable)
        if i > 0 and raw[i-1] == '+':
            explicit.add(syllable)
        # Keep older glossary syntax: 'ли+са' marks the preceding vowel.
        if (i+1 < len(raw) and raw[i+1] == '+'
                and (i+2 == len(raw) or raw[i+2] not in VOWELS)):
            explicit.add(syllable)
    if auto_yo:
        explicit.update(j for j,i in enumerate(vowel_positions) if raw[i] == 'ё')
    return next(iter(explicit)) if len(explicit) == 1 else None


def glossary_lines(raw: str) -> dict:
    """User-supplied, optional stress entries. No glossary is required.

    Supports 'княги́ня', '+ before vowel' and the old '+ after vowel' form.
    Unmarked words still protect names but do not assert lexical stress.
    """
    entries = {}
    for line in raw.splitlines()[:2000]:
        line = line.strip().split('#',1)[0].strip()
        if not line or len(line) > 120:
            continue
        norm = clean(line)
        if not re.fullmatch(r'[а-яё]+(?:[- ][а-яё]+)*', norm):
            continue
        entries[norm] = {'display':line,'accent':_stress_vowel_index(line, auto_yo=True)}
    return entries


def auto_accented_targets(manuscript: str) -> dict:
    """No-download stress reference for explicit acute marks and written ё.

    Russian unaccented text does NOT provide normative stress positions.
    A manuscript with e instead of ё cannot be reliably 'fixed' by a rule.
    """
    groups = {}
    spellings = {}
    unmarked_ambiguous = set()
    for match in TOKEN.finditer(manuscript):
        raw = match.group()
        norm = clean(raw)
        if len(norm) < 3 or not norm.isalpha() or raw.isupper():
            continue
        written = raw.casefold().replace('\u0301','').replace('+','')
        spellings.setdefault(norm,set()).add(written)
        stress = _stress_vowel_index(raw, auto_yo=True)
        if stress is None:
            if norm in AMBIGUOUS_STRESS:
                unmarked_ambiguous.add(norm)
            continue
        if sum(c in VOWELS for c in norm) < 2:
            continue
        group = groups.setdefault(norm, {})
        group[stress] = raw
    # Stop on confusable spellings like все/всё and on homographs where
    # other occurrences are unmarked: a single reference stress cannot
    # safely be applied to multiple contextual meanings.
    return {
        norm:{'display':next(iter(versions.values())),
              'accent':next(iter(versions))}
        for norm,versions in groups.items()
        if len(versions)==1 and norm not in unmarked_ambiguous
        and len(spellings.get(norm,())) == 1
    }


def auto_names(source: str) -> set[str]:
    """Likely mid-sentence proper names, not a definitive NER classifier."""
    # Filter sentence openings to avoid reporting ordinary capitalized words.
    matches=re.finditer(r'[А-ЯЁ][а-яё]{3,}',source)
    names=set()
    for m in matches:
        prefix=source[max(0,m.start()-12):m.start()]
        if not prefix.strip() or re.search(r'[.!?…]\s*$',prefix):
            continue
        names.add(clean(m.group()))
    return names


def annotate_term_issues(issues: list[dict], source: str, glossary: dict) -> None:
    names=auto_names(source)
    for item in issues:
        if item.get('kind') not in ('replacement','omission','extra'):continue
        tokens=[clean(t) for t in re.findall(r'[а-яёА-ЯЁ-]+',item.get('expected',''))]
        special=next((t for t in tokens if t in glossary or t in names),None)
        if not special: continue
        item['term_flag']=True
        item['term_word']=special
        item['reason']='Возможное искажение имени или специального термина «'+special+'». '+item.get('reason','')
        # Never promote a finding based only on capitalization/glossary.


def acoustic_stress_candidates(wav_path, absolute_start: float, inner_start: float,
                               inner_end: float, words: list[dict], glossary: dict,
                               limit: int = 12, *, manuscript: str = '') -> list[dict]:
    """Conservative *listening* hints only — never acoustic proof of stress.

    In addition to optional glossary entries, discover high-risk homographs
    directly in the manuscript and ASR words (no user dictionary required).
    The audio is used for timestamps and a silence gate, not to claim which
    meaning the narrator actually pronounced. Accent predictions stay OUT of
    the father's primary error list.
    """
    import wave
    import numpy as np
    if not words or limit <= 0:
        return []
    targets = {k:v for k,v in glossary.items()
               if isinstance(v,dict) and v.get('accent') is not None
               and ' ' not in k}
    source_words = {clean(m.group()) for m in TOKEN.finditer(manuscript)} if manuscript else None
    relevant = []
    for word in words:
        token = clean(str(word.get('word','')))
        if (token in targets or token in AMBIGUOUS_STRESS) and (
                source_words is None or token in source_words):
            relevant.append((word,token))
    if not relevant:
        return []
    with wave.open(str(wav_path), 'rb') as w:
        rate = w.getframerate()
        if rate != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
            return []
        raw = np.frombuffer(w.readframes(w.getnframes()),dtype='<i2')
    result = []
    for word,spelling in relevant:
        if len(result) >= limit:
            break
        t0,t1 = float(word.get('start',-1)),float(word.get('end',-1))
        if (t0 < inner_start or t0 >= inner_end or
                not .22 <= t1-t0 <= 1.8):
            continue
        a = max(0,int((t0-absolute_start)*rate))
        b = min(len(raw),int((t1-absolute_start)*rate))
        if b-a < int(rate*.18):
            continue
        fragment = raw[a:b].astype(np.float32)/32768.0
        rms = float(np.sqrt(np.mean(fragment*fragment)))
        if not np.isfinite(rms) or rms < .009:
            # Whisper can hallucinate words in a quiet/no-speech interval.
            continue
        item = targets.get(spelling)
        n = sum(ch in VOWELS for ch in spelling)
        if item and 2 <= n <= 6 and 0 <= item['accent'] < n:
            # Deliberately low-confidence: without phoneme/vowel alignment,
            # dividing a word evenly into syllables does not prove stress.
            border=np.linspace(0,len(fragment),n+1,dtype=int)
            energies=[float(np.sqrt(np.mean(fragment[border[i]:border[i+1]]**2)))
                      if border[i+1]>border[i] else 0 for i in range(n)]
            observed=int(np.argmax(energies))
            reference=energies[item['accent']]
            if (observed!=item['accent'] and energies[observed]>.045 and
                    energies[observed]>reference*2.5 and reference>.003):
                result.append({
                    'kind':'stress','severity':'review','confidence':'low',
                    'stress_signal':'acoustic_energy_mismatch',
                    'start':round(t0,2),'end':round(t1,2),
                    'spoken':word['word'],'expected':item['display'],
                    'reason':('Предполагаемое отличие ритмического акцента от ударения, '
                              'указанного в рукописи или словаре. Это ГРУБАЯ оценка энергии, '
                              'не распознавание ударной гласной; проверить на слух.'),
                    'id':hashlib.sha256(
                        f'stress-acoustic|{t0:.2f}|{spelling}'.encode()).hexdigest()[:14],
                })
            continue
        if spelling in AMBIGUOUS_STRESS:
            alternatives = AMBIGUOUS_STRESS[spelling]
            result.append({
                'kind':'stress','severity':'review','confidence':'low',
                'start':round(t0,2),'end':round(t1,2),
                'spoken':word['word'],
                'expected':' / '.join(alternatives),
                'reason':('Слово с двумя нормативными ударениями и разными значениями: '
                          + ' / '.join(alternatives) + '. Программа НЕ установила, '
                          'какой вариант прозвучал: проверьте по контексту на слух.'),
                'id':hashlib.sha256(
                    f'stress-homograph|{t0:.2f}|{spelling}'.encode()).hexdigest()[:14],
            })
    return result


def intonation_candidates(wav_path, absolute_start: float, inner_start: float,
                          inner_end: float, words: list[dict], manuscript: str,
                          limit: int = 6) -> list[dict]:
    """Flag only unusually strong falls at manuscript questions.

    Russian yes/no questions may legitimately have falling contours. Thus the
    output is experimental review-only, never an 'incorrect intonation' claim.
    """
    import wave
    import numpy as np
    # Find multi-word question endings and their ASR-aligned tail.
    questions=[]
    for sentence in re.findall(r'[^.!?]{8,}\?',manuscript):
        toks=re.findall(r'[а-яёА-ЯЁ]+',sentence)
        if len(toks)>=3:questions.append(tuple(clean(x) for x in toks[-3:]))
    if not questions:return []
    tokens=[clean(w['word']) for w in words]
    with wave.open(str(wav_path),'rb') as w:
        if w.getnchannels()!=1 or w.getsampwidth()!=2 or w.getframerate()!=16000:return []
        data=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2').astype(np.float32)/32768
    findings=[]
    for i in range(2,len(words)):
        if tuple(tokens[i-2:i+1]) not in questions:continue
        end=float(words[i]['end'])
        if end<inner_start or end>=inner_end:continue
        a=max(0,int((end-.85-absolute_start)*16000));b=min(len(data),int((end-absolute_start)*16000))
        if b-a<9600:continue
        signal=data[a:b]
        pitches=[]
        for j in range(0,len(signal)-960,640):
            y=signal[j:j+960]
            if float(np.sqrt(np.mean(y*y))) < .015:continue
            y=y-np.mean(y)
            corr=np.correlate(y,y,mode='full')[len(y)-1:]
            lo,hi=40,200  # F0 80..400 Hz at 16kHz
            if hi>=len(corr):continue
            lag=lo+int(np.argmax(corr[lo:hi]))
            if float(corr[lag])/(float(corr[0])+1e-6) > .65:
                pitches.append((j,float(16000/lag)))
        if len(pitches)<7:continue
        first=np.median([p for _,p in pitches[:max(2,len(pitches)//3)]])
        last=np.median([p for _,p in pitches[-max(2,len(pitches)//3):]])
        if first>100 and last < first*.68:
            start=max(inner_start,end-.85)
            row={'kind':'intonation','severity':'review','confidence':'low',
                 'start':round(start,2),'end':round(end,2),
                 'spoken':' '.join(w['word'] for w in words[max(0,i-4):i+1]),
                 'expected':'Вопросительное предложение в рукописи',
                 'reason':'В конце вопроса обнаружено заметное снижение основного тона. В русском языке это может быть нормой; это только подсказка для прослушивания, а не ошибка интонации.'}
            row['id']=hashlib.sha256(f'intonation|{start:.2f}'.encode()).hexdigest()[:14]
            findings.append(row)
            if len(findings)>=limit:break
    return findings
