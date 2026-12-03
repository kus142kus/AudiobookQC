"""Conservative manuscript/transcript comparison. Findings are REVIEW CANDIDATES.

Whisper is fallible. Never treat text differences as proof of a spoken mistake.
"""
from __future__ import annotations

from collections import defaultdict
from difflib import SequenceMatcher
import hashlib
import re

TOKEN_RE = re.compile(r"[^\W_]+(?:\u0301[^\W_]*)*(?:[-’'][^\W_]+(?:\u0301[^\W_]*)*)*", re.UNICODE)
IMPORTANT_SHORT = {"не", "ни", "нет", "без", "но", "или", "и", "а", "до", "после"}
# These few ё/е pairs encode different words and pronunciations. Most ё/е
# variants are mere spelling choices and must stay ignored by speech alignment.
# A model spelling contrast is a listening PROMPT, never proof of bad narration.
MEANINGFUL_YO_PAIRS = frozenset({
    frozenset(("все", "всё")),
    frozenset(("небо", "нёбо")),
    frozenset(("осел", "осёл")),
    frozenset(("мел", "мёл")),
    frozenset(("берег", "берёг")),
})

# Deliberately small and exact, so we do not match innocent word fragments.
OBSCENITIES = {"блядь", "блять", "нахуй", "пиздец", "ебать", "ёбать", "хуй", "сука"}



def normalize(s: str) -> str:
    return s.casefold().replace("ё", "е").replace("\u0301", "").replace("’", "'")


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text)


def high_impact_word_contrast(spoken: str, expected: str) -> bool:
    """One-word changes that could invert an action, subject or question.

    Never asserts the narrator erred. With independent ASR disagreement,
    surfaces a SHORT *listening task* instead of silently burying a potential
    change of action/tense/gender in the large full log. Normal weak-vowel,
    doubled-consonant and orthographic contrasts remain lower priority.
    """
    left, right = _word_parts(spoken), _word_parts(expected)
    if len(left) != 1 or len(right) != 1:
        return False
    a, b = left[0], right[0]
    if a == b or (not a.isalpha() or not b.isalpha()):
        return False
    if (low_value_difference(spoken, expected)
            or asr_vowel_uncertainty(spoken, expected)
            or asr_name_transcription_uncertainty(spoken, expected)):
        return False
    questions = {
        "как", "когда", "где", "куда", "откуда", "кто", "что",
        "зачем", "почему", "сколько", "какой", "какая", "какие",
    }
    if a in questions and b in questions:
        return True
    # Insertion/removal of a productive verbal prefix often changes the
    # action: мог/смог, стал/встал, уйти/идти (the latter does not qualify
    # on spelling alone). Require a complete unchanged three-letter stem.
    prefixes = ("пере", "при", "про", "под", "раз", "вы", "за", "на",
                "по", "от", "до", "об", "из", "в", "у", "с")
    for longer, shorter in ((a, b), (b, a)):
        for prefix in prefixes:
            if (longer.startswith(prefix) and longer[len(prefix):] == shorter
                    and len(shorter) >= 3):
                return True
    # A past-tense ending can change WHO did it or the number of people:
    # сделал/сделала, сделал/сделали, прочитал/прочитали.
    def past_form(word):
        for suffix in ("ла", "ло", "ли", "л"):
            if word.endswith(suffix) and len(word) - len(suffix) >= 3:
                return word[:-len(suffix)], suffix
        return None
    pa, pb = past_form(a), past_form(b)
    return bool(pa and pb and pa[0] == pb[0] and pa[1] != pb[1])


def high_impact_unconfirmed(item: dict) -> bool:
    """Surface rare serious suspects that the second model did not confirm.

    The father's MAIN queue must not silently lose a potentially omitted
    negative or an entire sentence because one ASR decoder disagreed.
    This is a LISTENING task, never an automatically established mistake.
    Ordinary short substitutions and similar Russian endings remain in the
    optional detailed journal so the editor is not overwhelmed.
    """
    if item.get('dual_confirmed') is True or item.get('dual_checked') is not True:
        return False
    kind = item.get('kind')
    expected = tokenize(str(item.get('expected', '')))
    spoken = tokenize(str(item.get('spoken', '')))
    negatives = {'не', 'ни', 'нет', 'без'}
    has_negative = bool({normalize(w) for w in expected + spoken} & negatives)
    if kind == 'omission':
        return len(expected) >= 4 or has_negative
    if kind == 'replacement':
        if fragile_negation_segmentation(' '.join(spoken), ' '.join(expected)):
            return False
        if has_negative and not low_value_difference(
                ' '.join(spoken), ' '.join(expected)):
            return True
        # A missing short action prefix or changed past-tense subject matters
        # even when GigaAM cannot confirm Whisper's hypothesis. Require
        # manuscript context: unanchored isolated tokens are ASR noise.
        context = tokenize(str(item.get('before_anchor', '')) + ' ' +
                           str(item.get('after_anchor', '')))
        return (len(context) >= 2 and
                high_impact_word_contrast(
                    ' '.join(spoken), ' '.join(expected)))
    if kind == 'repeat':
        return len(spoken) >= 4
    return False


def fmt_time(seconds: float) -> str:
    sec = max(0, int(seconds))
    return f"{sec // 3600:02}:{(sec % 3600) // 60:02}:{sec % 60:02}"


def match_anchor(book: list[str], spoken: list[str], cursor: int) -> tuple[int, int]:
    """Estimate book offset from exact four-word anchors with monotonic preference.

    Returned (estimated offset, anchor votes). Large text inputs remain manageable:
    only index a limited area after a previous successful alignment.
    """
    if len(spoken) < 4 or len(book) < 4:
        return max(0, cursor), 0
    if cursor <= 0:
        begin, end = 0, len(book)
    else:
        begin, end = max(0, cursor - 130), min(len(book), cursor + max(len(spoken) * 3, 1200))
    lookup = defaultdict(list)
    for i in range(begin, end - 3):
        key = tuple(book[i:i + 4])
        if len(lookup[key]) < 20:
            lookup[key].append(i)
    votes = defaultdict(int)
    for j in range(0, min(len(spoken) - 3, 200), 2):
        key = tuple(spoken[j:j + 4])
        for i in lookup.get(key, []):
            estimate = i - j
            if estimate >= -10 and (cursor <= 0 or estimate >= cursor - 120):
                votes[(estimate // 12) * 12] += 1
    if not votes:
        return max(0, cursor), 0
    best = max(votes, key=lambda x: (votes[x], -(abs(x - cursor) if cursor > 0 else x) / 100))
    return max(0, best), votes[best]


def weak_ending_change(before: list[str], after: list[str]) -> bool:
    """Only suppress identical spellings; never infer semantic equivalence from suffixes.

    Russian inflections and two-character changes can completely reverse meaning.
    All non-identical changes remain candidates for independent verification.
    """
    return len(before) == len(after) == 1 and normalize(before[0]) == normalize(after[0])


def recent_repeat(added: list[str], before: list[str], after: list[str]) -> bool:
    if len(added) < 3:
        return False
    phrase = [normalize(x) for x in added]
    left = [normalize(x) for x in before[-50:]]
    right = [normalize(x) for x in after[:50]]
    if len(phrase) >= 4:
        for window in (left, right):
            for i in range(0, len(window) - len(phrase) + 1):
                if window[i:i+len(phrase)] == phrase:
                    return True
    # Short self-corrections may be imperfect: e.g. "он быстрее... он быстро".
    for window in (left, right):
        if not window:
            continue
        for i in range(0, max(1, len(window) - len(phrase) + 1)):
            fragment = window[i:i + len(phrase)]
            if len(fragment) >= 3 and SequenceMatcher(None, phrase, fragment, autojunk=False).ratio() >= 0.82:
                return True
    return False


def detect_unscripted_profanity(book_tokens: list[str], words: list[dict]) -> list[dict]:
    """Review candidates, not definitive identification of a swear word.

    Only exact tokens absent from the entire manuscript are reported. If the
    manuscript contains the word at any location, prefer a manuscript alignment
    finding instead of a global profanity alert (fewer false alarms).
    """
    book_set = set(map(normalize, book_tokens))
    findings = []
    for w in words:
        token = normalize(w["word"])
        if token not in {normalize(x) for x in OBSCENITIES} or token in book_set:
            continue
        item = {
            "kind": "profanity", "severity": "high", "confidence": "low",
            "start": float(w["start"]), "end": float(w["end"]),
            "spoken": w["word"], "expected": "Не найдено в тексте книги",
            "reason": "В расшифровке обнаружено возможное бранное слово вне рукописи. Обязательно проверьте на слух: распознавание может ошибиться.",
        }
        key = f'{item["kind"]}|{item["start"]:.2f}|{item["spoken"]}'
        item["id"] = hashlib.sha256(key.encode("utf-8")).hexdigest()[:14]
        findings.append(item)
    return findings


# Recognition spelling, punctuation and inflection changes should not be
# automatically promoted to the Word report as a narrator's major mistake.
# Keep them in the complete log for review rather than deleting evidence.
NUMBER_FORMS = {
    "ноль": "0", "один": "1", "одна": "1", "первый": "1", "первая": "1",
    "два": "2", "две": "2", "второй": "2", "вторая": "2",
    "три": "3", "третий": "3", "третья": "3",
    "четыре": "4", "пять": "5", "шесть": "6", "семь": "7", "восемь": "8", "девять": "9",
    "десять": "10", "десятый": "10", "десятая": "10", "пятьсот": "500",
}


def _word_parts(value: str) -> list[str]:
    return [normalize(x) for x in tokenize(value)]


def _compact(parts: list[str]) -> str:
    return "".join(re.sub(r"[^\w]", "", x) for x in parts)


def _edit_distance(a: str, b: str) -> int:
    """Small, bounded Levenshtein for local typo-versus-word-change hints."""
    if len(a) > len(b):
        a, b = b, a
    row = list(range(len(a) + 1))
    for i, bc in enumerate(b, 1):
        next_row = [i]
        for j, ac in enumerate(a, 1):
            next_row.append(min(next_row[-1] + 1, row[j] + 1, row[j-1] + (ac != bc)))
        row = next_row
    return row[-1]


# Pairs that Russian speech recognition often spells differently despite the
# same or a conventionally expanded spoken form. These are review hints, not
# proof of a correct recording. Original candidates remain in project JSON.
_RUSSIAN_FINAL_DEVOICE = {frozenset(pair) for pair in (("з", "с"), ("б", "п"),
    ("д", "т"), ("г", "к"), ("ж", "ш"), ("в", "ф"))}
# Audibly identical Russian homophones despite different SPELLING and meaning.
# They are not a rerecording task: no ASR can infer different spoken consonants
# or vowels that the two written words do not actually have.
# Keep the raw candidate in project JSON for editorial context.
# Deliberately fixed exact pairs; never use approximate edit-distance rules.
_RUSSIAN_HOMOPHONES = {
    frozenset(pair) for pair in (
        ("компания", "кампания"),
        ("примерять", "примирять"),
        ("посветить", "посвятить"),
    )
}
# A first/second ASR text comparison is NOT an acoustic measurement.
# Russian names and spellings may be represented differently by both models;
# distinguish recurrent ORTHOGRAPHIC conventions from lexical substitutions.
# Crucially, do not apply edit-distance/phonetic-similarity suppression to
# arbitrary words: "войти/выйти" and other small changes can reverse meaning.
_RUSSIAN_CONSONANT_DOUBLE = re.compile(r"([бвгджзйклмнпрстфхцчшщ])\1")
_ASR_FRAGILE_NEGATION_SEGMENTATIONS = {
    # Two observed examples with no independently verified negation.
    # Other possible negation differences are NOT ignored automatically.
    frozenset(("они", "а не")),
    frozenset(("без чувств", "безчусно")),
}


def _one_letter_substitution(a: str, b: str, alternatives: frozenset) -> int | None:
    """Position of the ONLY changed character, restricted to an allowed pair."""
    if len(a) != len(b):
        return None
    changed = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    if len(changed) != 1:
        return None
    at = changed[0]
    return at if frozenset((a[at], b[at])) == alternatives else None


def _asr_orthography_convention(spoken: str, expected: str) -> str | None:
    """General, narrowly scoped writing conventions, not an ASR word list.

    These patterns yield *no evidence of an acoustic mistake*. They are safe
    for arbitrary book names and tokens, but NEVER applied to whole phrases
    or different inflections. Source JSON retains the raw discrepancy.
    """
    left, right = tokenize(spoken), tokenize(expected)
    if len(left) != 1 or len(right) != 1:
        return None
    a, b = normalize(left[0]), normalize(right[0])
    if (a == b or min(len(a), len(b)) < 5
            or not a.isalpha() or not b.isalpha()):
        return None
    if {a, b} & {"не", "ни", "нет", "без"}:
        return None
    # In Russian "ци" and "цы" after Ц can have the same /tsɨ/ sound.
    at = _one_letter_substitution(a, b, frozenset(("и", "ы")))
    if at is not None and at > 0 and a[at - 1] == "ц":
        return "Различие орфографии ци/цы после ц, не доказанная оговорка"
    # Doubled consonants are NOT safe spelling equivalences: "страна" vs
    # "странна" are two valid different words. Keep them in the complete
    # listening journal via asr_consonant_uncertainty(), not erase them.
    # A name with Е/Э after a vowel often differs only by transcription
    # convention: Габриель/Габриэль, Мариель/Мариэль and unfamiliar names.
    # A non-name or a changed E/Э after consonant is NOT auto-equivalent.
    at = _one_letter_substitution(a, b, frozenset(("е", "э")))
    name_like = left[0][:1].isupper() or right[0][:1].isupper()
    if (name_like and at is not None and at > 0
            and a[at - 1] in "аеёиоуыэюя"):
        return "Вариант написания собственного имени, не доказанная оговорка"
    return None


def asr_consonant_uncertainty(spoken: str, expected: str) -> bool:
    """Single doubled-consonant difference: uncertain audio, NOT equivalence.

    Both spellings might be real words with different meanings and stresses.
    Never silently remove from the FULL review journal.
    """
    left, right = _word_parts(spoken), _word_parts(expected)
    if len(left) != len(right) or len(left) != 1:
        return False
    a, b = left[0], right[0]
    return (abs(len(a) - len(b)) == 1 and min(len(a), len(b)) >= 5
            and a.isalpha() and b.isalpha()
            and _RUSSIAN_CONSONANT_DOUBLE.sub(r"\1", a)
                == _RUSSIAN_CONSONANT_DOUBLE.sub(r"\1", b))


def asr_vowel_uncertainty(spoken: str, expected: str) -> bool:
    """Uncertain one-word vowel hypotheses; never acoustically verified errors.

    Two ASR decoders frequently agree on the same *spelling* of unstressed
    vowels in unfamiliar words. This is a conservative REVIEW signal, not
    proof of correct narration or equivalence. Keep evidence in the detailed
    journal and allow explicit human findings to override it.

    Require identical length and all changed letters in restricted Russian
    transcription pairs; protect grammatical endings and high-risk pre/pri.
    """
    left, right = tokenize(spoken), tokenize(expected)
    if len(left) != 1 or len(right) != 1:
        return False
    a, b = normalize(left[0]), normalize(right[0])
    if len(a) != len(b) or len(a) < 6 or not a.isalpha() or not b.isalpha():
        return False
    if ({a[:3], b[:3]} == {"пре", "при"}
            and a.endswith(("ть", "ться", "ние", "ния", "ний", "вший", "вшая",
                            "вшее", "вшие", "ющий", "ющая", "ющее", "ющие"))):
        # Potential meaning-changing pre-/pri- prefixes in verbal forms.
        # Do NOT treat every unrelated word beginning "пре" as a prefix;
        # e.g. "прелата/прилата" is an ASR vowel guess, not a verb.
        return False
    if (a.endswith(("ение", "ания")) and b.endswith(("ение", "ания"))
            and a[-4:] == b[-4:]):
        # Same abstract-noun ending but different root can encode a different
        # meaning: примирение/примерение. Do not blanket-downgrade it.
        return False
    positions = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    if not positions or len(positions) > (2 if len(a) >= 11 else 1):
        return False
    # Inflection at the word ending can change agreement, tense, and meaning.
    if any(i < 1 or i >= len(a) - 2 for i in positions):
        return False
    # E/Ya may converge in weak Russian syllables in some names and
    # dialects, but spelling alone does NOT prove identical pronunciation.
    # Demote only an INTERNAL single-vowel transcription hypothesis for
    # acoustic review; never erase it from the full journal or suppress
    # meaning-changing short words, endings or multiple-word phrases.
    vowel_pairs = {frozenset(("е", "и")), frozenset(("о", "а")),
                   frozenset(("е", "я"))}
    # E/Э is a review-only ambiguous spelling for a probable proper name
    # even after a consonant. Unlike equivalent spellings after a vowel,
    # this may represent a real different sound.
    looks_named = left[0][:1].isupper() or right[0][:1].isupper()
    if any(frozenset((a[i], b[i])) not in
           (vowel_pairs | ({frozenset(("е", "э"))} if looks_named else set()))
           for i in positions):
        return False
    return True


def asr_name_transcription_uncertainty(spoken: str, expected: str) -> bool:
    """Compound spelling variation in long proper names, review-only.

    Examples include an E/Э transcription plus a duplicated consonant.
    Never equate arbitrary similar words, different names, or multiple
    changed consonants. Short grammatical words remain untouched.
    """
    left, right = tokenize(spoken), tokenize(expected)
    if len(left) != len(right) or len(left) != 1:
        return False
    if not (left[0][:1].isupper() or right[0][:1].isupper()):
        return False
    a, b = normalize(left[0]), normalize(right[0])
    if min(len(a), len(b)) < 5 or not a.isalpha() or not b.isalpha():
        return False
    # Contract only duplicated consonants, not any other edit.
    a0 = _RUSSIAN_CONSONANT_DOUBLE.sub(r"\1", a)
    b0 = _RUSSIAN_CONSONANT_DOUBLE.sub(r"\1", b)
    # Foreign surnames ending in -ейнье may be written by ASR without
    # the glide й, and sometimes with и/е as well. This is REVIEW, not a
    # universal pronunciation equivalence or a confirmed narrator mistake.
    for source, recognized in ((a0, b0), (b0, a0)):
        for i in range(1, len(source) - 1):
            if source[i] != "й" or source[i-1] not in "еи" or source[i+1] not in "нл":
                continue
            shortened = source[:i] + source[i+1:]
            if shortened == recognized:
                return True
            if len(shortened) == len(recognized):
                changed = [j for j,(x,y) in enumerate(zip(shortened,recognized)) if x!=y]
                if (len(changed)==1 and
                        frozenset((shortened[changed[0]], recognized[changed[0]]))
                        == frozenset(("е","и"))):
                    return True
    if a0 == b0:
        return asr_consonant_uncertainty(spoken, expected)
    if len(a0) != len(b0):
        return False
    differences = [i for i, (x, y) in enumerate(zip(a0, b0)) if x != y]
    if len(differences) != 1:
        return False
    i = differences[0]
    if i < 1 or i >= len(a0) - 1:
        return False
    # Only an ambiguous vowel change; never a changed consonant.
    return frozenset((a0[i], b0[i])) in {
        frozenset(("е", "э")), frozenset(("е", "и")),
        frozenset(("а", "о"))}


def asr_cluster_devoicing_uncertainty(spoken: str, expected: str) -> bool:
    """One voiced/unvoiced consonant directly before a voiceless consonant.

    This often becomes the same Russian sound by assimilation (e.g. дк/тк).
    The written distinction is still preserved in the full journal.
    """
    left, right = _word_parts(spoken), _word_parts(expected)
    if len(left) != 1 or len(right) != 1:
        return False
    a, b = left[0], right[0]
    if len(a) != len(b) or len(a) < 6 or not a.isalpha() or not b.isalpha():
        return False
    changes = [i for i,(x,y) in enumerate(zip(a,b)) if x != y]
    if len(changes) != 1:
        return False
    pos = changes[0]
    return (0 < pos < len(a)-1 and a[pos+1] == b[pos+1]
            and a[pos+1] in "кптсфшчцх"
            and frozenset((a[pos], b[pos])) in _RUSSIAN_FINAL_DEVOICE)


def asr_vowel_devoicing_uncertainty(spoken: str, expected: str) -> bool:
    """One weak vowel + final voiced/devoiced consonant, review only.

    Orthographic hypotheses like прелат / прилад can represent the same
    acoustic syllables, but never pretend speech sound is independently
    verified by two text decoders. Do not equate any other word endings.
    """
    left, right = _word_parts(spoken), _word_parts(expected)
    if len(left) != 1 or len(right) != 1:
        return False
    a, b = left[0], right[0]
    if len(a) != len(b) or len(a) < 6 or not a.isalpha() or not b.isalpha():
        return False
    if frozenset((a[-1], b[-1])) not in _RUSSIAN_FINAL_DEVOICE:
        return False
    return asr_vowel_uncertainty(a[:-1] + "а", b[:-1] + "а")


def fragile_negation_segmentation(spoken: str, expected: str) -> bool:
    """Detect a one-word / fake-negation tokenization hypothesis.

    Never suppress a genuine separate 'не' in the manuscript: the unsplit
    token must itself contain the sequence 'не' and be at least five letters.
    'онемев' / 'а не мев' is ambiguous ASR segmentation; 'он' / 'он не'
    is a real candidate and is NOT marked fragile.
    """
    left = _word_parts(spoken)
    right = _word_parts(expected)
    if frozenset((' '.join(left), ' '.join(right))) in _ASR_FRAGILE_NEGATION_SEGMENTATIONS:
        return True
    for one, many in ((left, right), (right, left)):
        if len(one) != 1 or len(many) not in (2, 3):
            continue
        if 'не' not in many or len(one[0]) < 5 or 'не' not in one[0]:
            continue
        if max(map(len, many)) > 4:
            continue
        compact = ''.join(many)
        if abs(len(compact) - len(one[0])) > 1:
            continue
        if _edit_distance(compact, one[0]) <= 1:
            return True
    return False


_ORDINAL_STEMS = {
    1: "перв", 2: "втор", 3: "трет", 4: "четверт", 5: "пят", 6: "шест",
    7: "седьм", 8: "восьм", 9: "девят", 10: "десят", 11: "одиннадцат",
    12: "двенадцат", 13: "тринадцат", 14: "четырнадцат",
    15: "пятнадцат", 16: "шестнадцат", 17: "семнадцат",
    18: "восемнадцат", 19: "девятнадцат", 20: "двадцат",
}


def _roman_int(value: str) -> int | None:
    # Only an explicitly uppercase Roman numeral, not an ordinary Cyrillic
    # or Latin word. Do not equate numerals with arbitrary nearby words.
    if not re.fullmatch(r"[IVXLCDM]{1,6}", value):
        return None
    weights = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total = 0
    for i, char in enumerate(value):
        weight = weights[char]
        total += -weight if i+1 < len(value) and weight < weights[value[i+1]] else weight
    if not (1 <= total <= 20):
        return None
    # Only accept conventional Roman spellings.
    def roman(n: int) -> str:
        output = ""
        for number, name in ((10,"X"),(9,"IX"),(5,"V"),(4,"IV"),(1,"I")):
            count, n = divmod(n, number)
            output += name * count
        return output
    return total if roman(total) == value else None


def pronunciation_equivalence(spoken: str, expected: str) -> str | None:
    """Return narrowly evidenced pronunciation/formatting noise, if any.

    This is only a severity hint for automatic candidates; it never deletes
    raw evidence or suppresses an explicitly verified user-added finding.
    """
    left, right = tokenize(spoken), tokenize(expected)
    if len(left) != 1 or len(right) != 1:
        return None
    a, b = normalize(left[0]), normalize(right[0])
    if a == b:
        return "Различие регистра, ё/е или пунктуации"
    if {a, b} & {"не", "ни", "нет", "без"}:
        return None
    # Declension-aware abbreviation expansions: 'г-на' is read aloud as
    # 'господина'. The exact pair is a format convention, not a misreading.
    # Never normalize an abbreviation to an incompatible grammatical case.
    expansions = {
        "г-н": "господин", "г-на": "господина",
        "г-ну": "господину", "г-ном": "господином",
        "г-жа": "госпожа", "г-жи": "госпожи",
        "г-же": "госпоже", "г-жу": "госпожу",
        "д-р": "доктор", "св": "святой",
    }
    if expansions.get(a) == b or expansions.get(b) == a:
        return "Общепринятое раскрытие сокращения при чтении"
    convention = _asr_orthography_convention(spoken, expected)
    if convention:
        return convention
    if frozenset((a, b)) in _RUSSIAN_HOMOPHONES:
        return "Русские омофоны: орфографическую разницу невозможно услышать"
    # 'св.' is routinely read 'святой', 'святая', 'святого' etc.
    if any((ab == "св" and long.startswith("свят") and len(long) >= 5)
           for ab, long in ((a,b),(b,a))):
        return "Раскрытие сокращения «св.»"
    for numeral, spoken_word in ((left[0], b), (right[0], a)):
        number = _roman_int(numeral)
        stem = _ORDINAL_STEMS.get(number)
        if stem and spoken_word.startswith(stem) and len(spoken_word) > len(stem):
            return "Римское число прочитано порядковым числительным"
    # Voiceless/voiced word-final pairs are indistinguishable in standard
    # Russian pronunciation. An all-caps acronym is NOT covered.
    if (len(a) >= 3 and len(b) >= 3 and a[:-1] == b[:-1]
            and frozenset((a[-1], b[-1])) in _RUSSIAN_FINAL_DEVOICE
            and not any(w.isupper() and len(w) > 1 for w in (left[0],right[0]))):
        return "Оглушение конечной согласной: варианты могут звучать одинаково"
    return None


def low_value_difference(spoken: str, expected: str) -> bool:
    """Only provable orthographic/reading equivalents are low value.

    Edit distance and shared stems are *not* used: включить/выключить,
    войти/выйти, купить/курить can be consequential despite similar letters.
    """
    left, right = _word_parts(spoken), _word_parts(expected)
    if not left or not right:
        return False
    if left == right or pronunciation_equivalence(spoken, expected):
        return True
    if len(left) == len(right) == 1:
        a, b = left[0], right[0]
        if a in IMPORTANT_SHORT or b in IMPORTANT_SHORT:
            return False
        return NUMBER_FORMS.get(a, a) == NUMBER_FORMS.get(b, b)
    return _compact(left) == _compact(right)


def close_inflection_candidate(spoken: str, expected: str) -> bool:
    """Hint for lower-priority review when ASR confuses similar word endings.

    This does NOT mean the words are semantically interchangeable. A narrator
    may really read the wrong ending: keep the original candidate in JSON.
    """
    left, right = _word_parts(spoken), _word_parts(expected)
    if len(left) != 1 or len(right) != 1:
        return False
    a, b = left[0], right[0]
    if (a == b or min(len(a), len(b)) < 7 or a in IMPORTANT_SHORT or b in IMPORTANT_SHORT
            or any(ch.isdigit() for ch in a+b)):
        return False
    if a.endswith(("ся", "сь")) != b.endswith(("ся", "сь")):
        return False
    common = 0
    for x, y in zip(a, b):
        if x != y:
            break
        common += 1
    return common >= 6 and len(a) - common <= 2 and len(b) - common <= 2


def chapter_heading_candidate(spoken: str, expected: str) -> bool:
    """A numbered heading may be spoken as 'Глава первая': ranking hint only."""
    left, right = _word_parts(spoken), _word_parts(expected)
    all_words = left + right
    return (any(word in ("глава", "главы", "главу") for word in all_words)
            and any(word.isdigit() for word in all_words)
            and any(word in NUMBER_FORMS for word in all_words))



def effective_severity(issue: dict) -> str:
    """Conservative rank for old and new transcript candidates.

    The Word report only lists strong *candidates*. One-word differences are
    inherently uncertain with Whisper, so they remain in the complete log.
    """
    kind = issue.get("kind", "")
    original = issue.get("severity", "review")
    # An explicit human finding is always visible. For ASR candidates, even
    # agreement by two models cannot turn a formatting/pronunciation variant
    # into evidence of a narrator mistake.
    if kind == 'manual':
        return 'high'
    if issue.get('project_variant_allowed'):
        return 'review'
    if kind == 'replacement' and not (
            issue.get('dual_confirmed') and
            high_impact_word_contrast(issue.get('spoken', ''), issue.get('expected', ''))
        ) and (
            low_value_difference(issue.get('spoken', ''), issue.get('expected', ''))
            or close_inflection_candidate(issue.get('spoken', ''), issue.get('expected', ''))
            or asr_vowel_uncertainty(issue.get('spoken', ''), issue.get('expected', ''))
            or asr_name_transcription_uncertainty(issue.get('spoken', ''), issue.get('expected', ''))
            or asr_cluster_devoicing_uncertainty(issue.get('spoken', ''), issue.get('expected', ''))
            or asr_vowel_devoicing_uncertainty(issue.get('spoken', ''), issue.get('expected', ''))
            or asr_consonant_uncertainty(issue.get('spoken', ''), issue.get('expected', ''))
            or chapter_heading_candidate(issue.get('spoken', ''), issue.get('expected', ''))):
        # Even two models can agree on spelling, a weak ending or a chapter
        # title. Keep this as review evidence, not a primary error.
        return 'review'
    if issue.get('dual_confirmed') and original == 'high' and kind in ('replacement', 'extra', 'omission', 'repeat'):
        return 'high'
    if kind == "uncertain":
        return "review"
    if kind in ("repeat", "clipping", "profanity"):
        return original
    old, new = issue.get("expected", ""), issue.get("spoken", "")
    left, right = _word_parts(new), _word_parts(old)
    if kind == "replacement":
        if low_value_difference(new, old):
            return "review"
        # Chapter labels often contain digits in a manuscript and words in
        # narration, and should not dominate a narratorial error report.
        if ("глава" in left or "глава" in right or "главы" in left or "главы" in right) and (
                any(x.isdigit() for x in left+right) or any(x in NUMBER_FORMS for x in left+right)):
            return "review"
        # A negation change matters only with stable neighbouring context;
        # otherwise a split recognition artefact like 'книги не до' is likely.
        if (set(left) ^ set(right)) & {"не", "ни", "без", "нет"}:
            if len(set(left) & set(right)) >= 1:
                return "high"
            return "review"
        if left and right and left[0] in ("не", "ни", "без", "нет") and left[0] == right[0] and left != right:
            return "high"
        # A single isolated word/short broken token can be a serious slip,
        # but with a small model it is too uncertain to assert as important.
        if min(len(left), len(right)) <= 1:
            return "review"
        if len(left) <= 2 and len(right) <= 2:
            # Short idioms/invocations are frequently hallucinated or split
            # differently by small ASR models. Leave for review in the full log.
            return "review"
        # No character-similarity suppression. Independent checking decides
        # whether a near-spelled phrase is important or just ASR noise.
        return original
    if kind == "omission":
        if len(right) < 3 and not any(x in {"не", "ни", "нет", "без"} for x in right):
            return "review"
    if kind == "extra":
        if len(left) < 5:
            return "review"
    return original


def find_explicit_repeats(words: list[dict], book_norm: list[str], prev_tail: list[str] | None = None) -> list[dict]:
    """Flag strong near-adjacent verbatim repetitions not already caught by alignment.

    This is intentionally conservative: 5+ words, within 25 words, and the
    repeated expression is absent as a consecutive repeat in the manuscript.
    """
    norm = [normalize(w["word"]) for w in words]
    result = []
    seen_starts = set()
    for second in range(5, len(norm) - 4):
        if second in seen_starts:
            continue
        for distance in range(5, min(26, second + 1)):
            first = second - distance
            match_len = 0
            while (second + match_len < len(norm) and first + match_len < second
                   and norm[first + match_len] == norm[second + match_len]
                   and match_len < 25):
                match_len += 1
            if match_len < 5:
                continue
            # If manuscript legitimately repeats this exact phrase, lower confidence.
            phrase = norm[second:second + match_len]
            repeated_in_source = False
            for j in range(len(book_norm) - len(phrase) * 2 + 1):
                if book_norm[j:j+len(phrase)] == phrase and book_norm[j+len(phrase):j+2*len(phrase)] == phrase:
                    repeated_in_source = True
                    break
            if repeated_in_source:
                continue
            result.append({
                "kind": "repeat", "severity": "high", "confidence": "medium",
                "start": words[second]["start"], "end": words[second+match_len-1]["end"],
                "spoken": " ".join(w["word"] for w in words[first:second+match_len]),
                "expected": "Одно чтение этого фрагмента (проверить по оригиналу)",
                "reason": "Фраза повторена почти подряд. Возможно, первый дубль нужно удалить. Проверьте запись.",
            })
            seen_starts.update(range(second, second+match_len))
            break
    return result


def compare(book_tokens: list[str], words: list[dict], cursor: int = 0,
            prev_tail_words: list[dict] | None = None, *,
            part_start: float = 0.0, part_end: float | None = None,
            total_duration: float | None = None,
            is_final_part: bool = False) -> tuple[list[dict], int, dict]:
    """Align one completed time-part to the manuscript.

    Word dict has absolute-time start/end and actual word. Cursor is a monotonic
    manuscript token offset, checkpointed after every completed part.
    """
    if not words:
        # Keep the TRUE time interval. Earlier code wrote 00:00:00 for every
        # empty later part and reused its ID whenever the manuscript cursor
        # had not moved. Those blind spots became indistinguishable and
        # showed the WRONG location in Word and the audio player.
        interval_start = max(0.0, float(part_start))
        interval_end = max(interval_start, float(
            part_end if part_end is not None else interval_start))
        issue = {
            "kind": "uncertain", "severity": "review", "confidence": "low",
            "alignment_failure": True, "alignment_failure_reason": "no_speech_recognized",
            "start": round(interval_start, 2),
            "end": round(interval_end, 2),
            "spoken": "Речь не распознана",
            "expected": "Рукопись не сверена для этого интервала",
            "reason": (
                "В этом интервале распознаватель не вернул слов. Это не "
                "доказательство тишины, пропуска текста или правильного чтения. "
                "Проверьте фрагмент на слух; точный непроверенный текст "
                "невозможно восстановить без надёжного выравнивания."
            ),
        }
        fingerprint = (f"empty|{cursor}|{interval_start:.2f}|"
                       f"{interval_end:.2f}")
        issue["id"] = hashlib.sha256(fingerprint.encode()).hexdigest()[:14]
        return [issue], cursor, {
            "matched": 0, "alignment_failure": True,
            "note": "Речь не распознана: весь временной интервал требует ручной проверки"
        }
    spoken = [w["word"] for w in words]
    source_norm = [normalize(w) for w in book_tokens]
    spoken_norm = [normalize(w) for w in spoken]
    offset, votes = match_anchor(source_norm, spoken_norm, cursor)
    start = max(0, offset - 35)
    # Include adequate manuscript headroom for omitted text, but no whole-book O(N²) alignment.
    end = min(len(book_tokens), start + max(len(spoken) * 2 + 160, 400))
    expected = source_norm[start:end]
    sm = SequenceMatcher(None, expected, spoken_norm, autojunk=len(spoken) > 1200)
    blocks = [b for b in sm.get_matching_blocks() if b.size >= 2]
    matched = sum(b.size for b in blocks)
    quality = round(matched / max(1, len(spoken_norm)), 3)
    # No confident anchor or too little overlap: do not hallucinate dozens of typos.
    if not blocks or quality < 0.40:
        uncertain = {
            "kind": "uncertain", "severity": "review", "confidence": "low",
            "alignment_failure": True, "alignment_failure_reason": "unreliable_text_audio_match",
            "start": words[0]["start"], "end": words[-1]["end"],
            "spoken": " ".join(spoken[:15]), "expected": "Не удалось надёжно сопоставить с рукописью",
            "reason": "Недостаточное совпадение распознавания и текста. Проверьте соответствие файлов или качество речи.",
        }
        uncertain["id"] = hashlib.sha256(("uncertain|" + str(uncertain["start"]) + "|" + uncertain["spoken"]).encode("utf-8")).hexdigest()[:14]
        return [uncertain], cursor, {"matched": quality, "votes": votes, "note": "Низкое качество выравнивания"}
    first, last = blocks[0], blocks[-1]
    lower_a, upper_a = first.a, last.a + last.size
    lower_b, upper_b = first.b, last.b + last.size
    issues = []
    # A failed alignment at the edge should be visible rather than silently lost;
    # small unmatched edges are intentionally ignored (usual ASR word boundaries).
    for edge_start, edge_end, edge_name in ((0, lower_b, "начале"), (upper_b, len(words), "конце")):
        if edge_end - edge_start >= 8:
            fragment = words[edge_start:edge_end]
            issues.append({
                "kind": "uncertain", "severity": "review", "confidence": "low",
                "start": float(fragment[0]["start"]), "end": float(fragment[-1]["end"]),
                "spoken": " ".join(w["word"] for w in fragment[:30]),
                "expected": "Нужна ручная сверка с рукописью",
                "reason": f"В {edge_name} части несколько слов не удалось уверенно сопоставить с текстом.",
            })
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        # Ignore edges: we may have selected a manuscript window starting or
        # ending in the middle of a spoken word/sentence.
        if i1 < lower_a or i2 > upper_a or j1 < lower_b or j2 > upper_b:
            continue
        old = book_tokens[start+i1:start+i2]
        new = spoken[j1:j2]
        if weak_ending_change(old, new):
            continue
        if j1 < len(words):
            t_start = words[j1]["start"]
            t_end = words[max(j1, j2-1)]["end"]
        else:
            t_start = words[-1]["end"]
            t_end = t_start
        if tag == "insert":
            repeat = recent_repeat(new, book_tokens[max(0,start+i1-50):start+i1], book_tokens[start+i1:start+i1+50])
            kind = "repeat" if repeat else "extra"
            sev = "high" if repeat or len(new) >= 4 else "review"
            reason = ("Вне текста звучит дополнительное повторное чтение; вероятный дубль."
                      if repeat else "Произнесены слова, которых нет в исходном тексте. Возможно, самопоправка или реплика.")
        elif tag == "delete":
            kind, sev = "omission", "high" if len(old) >= 2 or normalize(old[0]) == "не" else "review"
            reason = "В записи не обнаружен фрагмент исходного текста. Требуется прослушивание."
        else:
            kind = "replacement"
            sev = "high" if len(old) >= 2 or len(new) >= 2 or (old and new and normalize(old[0]) != normalize(new[0])) else "review"
            reason = "Распознанная речь расходится с оригиналом; возможно, оговорка или неверный термин."
        if max(len(old), len(new)) > 45:
            kind, sev = "uncertain", "review"
            reason = "Большой несовпадающий участок. Возможна ошибка синхронизации; прослушайте вручную."
        issues.append({
            "kind":kind,"severity":sev,"confidence":"medium" if sev == "high" else "low",
            # A >45-word diff between two stable matching anchors can mean
            # an entire missing paragraph. Preserve it as an UNCONFIRMED
            # serious listening task in the short Word, never a proven error.
            "long_discrepancy": max(len(old),len(new)) > 45,
            "disputed_word_count": max(len(old),len(new)),
            "start":round(float(t_start),2), "end":round(float(t_end),2),
            # Preserve the FULL disputed span even when the alignment is
            # uncertain (>45 tokens). In the father's complete Word journal
            # long texts live outside the narrow table, and neither the raw
            # evidence nor its manuscript correction may be silently clipped.
            # An uncertain alignment remains only a LISTENING CANDIDATE.
            "spoken":" ".join(new) or "—",
            "expected":" ".join(old) or "—",
            # Context anchors enable an *independent* ASR model to check an
            # omitted passage instead of relying only on Whisper silence.
            "before_anchor":" ".join(book_tokens[max(0,start+i1-4):start+i1]),
            "after_anchor":" ".join(book_tokens[start+i2:start+i2+4]),
            "book_start_token": start+i1,
            "book_end_token": start+i2,
            "reason":reason,
        })
    # General speech alignment folds ё into е to suppress pronunciation and
    # writing noise. On genuinely meaning-changing minimal pairs it may hide
    # a real mistake, so preserve only aligned pairs as TIME-CODED, LOW-
    # CONFIDENCE listening hints. ASR spelling cannot establish true stress.
    for block in blocks:
        for k in range(block.size):
            source_idx = start + block.a + k
            speech_idx = block.b + k
            if source_idx >= len(book_tokens) or speech_idx >= len(words):
                continue
            manuscript_form = book_tokens[source_idx].casefold()
            guessed_form = spoken[speech_idx].casefold()
            if frozenset((manuscript_form, guessed_form)) not in MEANINGFUL_YO_PAIRS:
                continue
            issues.append({
                "kind": "stress", "severity": "review", "confidence": "low",
                "stress_signal": "meaningful_yo_contrast",
                "start": round(float(words[speech_idx]["start"]), 2),
                "end": round(float(words[speech_idx]["end"]), 2),
                "spoken": spoken[speech_idx], "expected": book_tokens[source_idx],
                "book_start_token": source_idx, "book_end_token": source_idx + 1,
                "reason": (
                    "Е/Ё здесь могут менять звучание и смысл слова. "
                    "Разница в написании гипотезы ASR НЕ доказывает ошибку "
                    "диктора: обязательно прослушайте указанное место."
                ),
            })
    # Detect a manuscript gap BETWEEN adjacent finished time-parts. Stage A
    # checked only the beginning and end of the whole recording, and suppressed
    # outer opcodes at every internal 20-minute boundary. A missing phrase
    # straddling a boundary could therefore disappear without any warning.
    #
    # The checkpoint cursor is the first not-yet-consumed manuscript token from
    # the previous part. Compare it with the first RELIABLY matched manuscript
    # token from this part, not with the approximate match_anchor offset.
    # Small differences (1-2 words) occur naturally from ASR edge rounding;
    # larger gaps are MANUAL REVIEW CANDIDATES, never proven narrator mistakes.
    first_matched_token = start + first.a
    boundary_gap = first_matched_token - cursor
    # One missed 'не' can reverse a whole sentence. Usually 1-2 words at
    # time-part boundaries are ASR rounding, but NEVER silently ignore a
    # short gap containing a manuscript negation.
    negative_words = {"не", "ни", "нет", "без"}
    joint_short_negative = (
        0 < boundary_gap < 3 and
        any(normalize(w) in negative_words
            for w in book_tokens[cursor:first_matched_token]))
    if (cursor > 0 and prev_tail_words and votes >= 2 and quality >= 0.60
            and first.b <= 12 and
            ((3 <= boundary_gap <= 120) or joint_short_negative)):
        missing = book_tokens[cursor:first_matched_token]
        # Attach warning to the current part at the actual joint. The
        # neighboring words remain included as evidence for the verifier.
        joint = max(0.0, float(part_start))
        near = max(joint, float(words[min(first.b,len(words)-1)]["start"]))
        issues.append({
            "kind": "omission", "severity": "review", "confidence": "low",
            "boundary_candidate": True, "boundary_edge": "part_joint",
            "start": joint, "end": near,
            "spoken": "—",
            "expected": " ".join(missing),
            "missing_word_count": len(missing),
            "book_start_token": cursor, "book_end_token": first_matched_token,
            "before_anchor": " ".join(book_tokens[max(0,cursor-5):cursor]),
            "after_anchor": " ".join(book_tokens[first_matched_token:first_matched_token+5]),
            "reason": "На стыке соседних частей записи возможно пропущен текст рукописи. "
                      "Это НЕ подтверждённая ошибка: прослушайте границу частей и проверьте исходник.",
        })
    elif (cursor > 0 and prev_tail_words and votes >= 2 and quality >= 0.60
          and first.b <= 12 and boundary_gap > 120):
        # A giant jump is more likely loss of synchronization than a genuine
        # 120+-word silence. Preserve a warning without claiming an omission.
        issues.append({
            "kind": "uncertain", "severity": "review", "confidence": "low",
            "boundary_candidate": True, "boundary_edge": "part_joint",
            "start": max(0.0, float(part_start)),
            "end": max(0.0, float(part_start)),
            "spoken": "Смещение более 120 слов на стыке частей",
            "expected": "Нужна ручная сверка рукописи и аудиозаписи",
            "missing_word_count": boundary_gap,
            "book_start_token": cursor, "book_end_token": first_matched_token,
            "reason": "Возможна потеря синхронизации между двумя частями. "
                      "Проверьте границу на слух; пропуск текста не доказан.",
        })

    # Whole-recording boundaries require an explicit warning. For intermediate
    # 20-minute chunks a whole-file trailing/leading warning would be noisy;
    # the per-joint cursor test above reports material gaps instead.
    # This is a listening candidate even if GigaAM cannot prove silence.
    leading_end = start + first.a
    if (part_start <= 0.001 and cursor == 0 and leading_end >= 1
            and (leading_end >= 3 or
                 any(normalize(w) in negative_words
                     for w in book_tokens[:leading_end]))
            and votes >= 1):
        missing = book_tokens[:leading_end]
        issues.append({
            "kind": "omission", "severity": "review", "confidence": "low",
            "boundary_candidate": True, "boundary_edge": "start",
            "start": max(0.0, float(words[0]["start"])-0.25),
            "end": float(words[0]["start"]),
            "spoken": "—", "expected": " ".join(missing),
            "missing_word_count": len(missing),
            "book_start_token": 0, "book_end_token": leading_end,
            "before_anchor": "", "after_anchor": " ".join(book_tokens[leading_end:leading_end+5]),
            "reason": "В начале всей записи, возможно, не прочитан фрагмент рукописи. "
                      "Проверить вручную: начало записи может содержать вступление, а распознавание ошибаться.",
        })
    final_cursor = start + last.a + last.size
    trailing = book_tokens[final_cursor:]
    if (is_final_part and final_cursor < len(book_tokens)
            and (len(trailing) >= 3 or
                 any(normalize(w) in negative_words for w in trailing))
            and votes >= 1):
        missing = book_tokens[final_cursor:]
        issues.append({
            "kind": "omission", "severity": "review", "confidence": "low",
            "boundary_candidate": True, "boundary_edge": "end",
            "start": float(words[-1]["end"]),
            "end": max(float(words[-1]["end"]),float(part_end or words[-1]["end"])),
            "spoken": "—", "expected": " ".join(missing),
            "missing_word_count": len(missing),
            "book_start_token": final_cursor, "book_end_token": len(book_tokens),
            "before_anchor": " ".join(book_tokens[max(0,final_cursor-5):final_cursor]),
            "after_anchor": "",
            "reason": "После последних распознанных слов возможно отсутствие окончания рукописи. "
                      "Проверить вручную: запись и текст могут иметь разные границы.",
        })
    # Include the preceding part tail so a duplicated sentence crossing a report
    # boundary is still found and assigned to the new part.
    repeats = find_explicit_repeats((prev_tail_words or []) + words, expected)
    repeats = [r for r in repeats if r["start"] >= words[0]["start"]]
    # Remove overlapping duplicate warnings, favour alignment-derived repeats.
    for r in repeats:
        if not any(x["kind"] == "repeat" and abs(x["start"]-r["start"]) < 8 for x in issues):
            issues.append(r)
    for issue in issues:
        issue["severity"] = effective_severity(issue)
        if issue["severity"] != "high" and issue.get("confidence") != "low":
            issue["confidence"] = "low"
        digest = f'{issue["kind"]}|{issue["start"]:.2f}|{issue["spoken"]}|{issue["expected"]}'
        issue["id"] = hashlib.sha256(digest.encode("utf-8")).hexdigest()[:14]
    issues.sort(key=lambda x: (x["start"], x["kind"]))
    new_cursor = min(len(book_tokens), max(cursor, start + last.a + last.size))
    return issues, new_cursor, {"matched": quality, "votes": votes, "note": "Кандидаты на исправление, не доказанные ошибки"}


def attach_sentence_context(manuscript: str, issues: list[dict]) -> None:
    """Attach the ORIGINAL manuscript sentence around token-aligned findings.

    Word and UI present a full sentence (truncated for extremely long prose),
    not just two isolated words. Does not change the underlying alignment.
    """
    spans = list(TOKEN_RE.finditer(manuscript))
    for issue in issues:
        index = issue.get('book_start_token')
        if not isinstance(index, int) or not spans:
            continue
        index = min(max(0, index), len(spans)-1)
        position = spans[index].start()
        left = max(manuscript.rfind(mark, 0, position) for mark in '.!?\n')
        right_edges = [manuscript.find(mark, position) for mark in '.!?\n']
        valid = [edge for edge in right_edges if edge >= 0]
        right = min(valid)+1 if valid else len(manuscript)
        fragment = manuscript[left+1:right].strip()
        # Avoid oversized DOCX table cells on manuscripts with no punctuation.
        if len(fragment) > 400:
            begin = max(left+1, position-160)
            end = min(right, position+240)
            fragment = ('…' if begin > left+1 else '') + manuscript[begin:end].strip() + ('…' if end < right else '')
        issue['book_context'] = re.sub(r'\s+', ' ', fragment)
