"""Conservative independent evidence for useful non-speech sound defects.

Do not turn every sound-classifier guess into a narrator correction.
"""
from __future__ import annotations
import math

ACTIONABLE_EVENTS = frozenset({
    'cough', 'sneeze', 'knock', 'tap', 'slam', 'doorbell',
    'telephone bell', 'ringtone', 'alarm', 'keyboard', 'typing', 'dog',
})
SOUND_KINDS = frozenset({'sound_event', 'clipping', 'hum', 'hiss', 'level_jump'})


def select_actionable_sounds(issues: list[dict], reviews: dict | None = None,
                             *, start: float | None = None,
                             end: float | None = None) -> list[dict]:
    """Qualify significant sound events, de-duplicate repeated classifier frames.

    Never treat a high model score as PROOF of a recording mistake. Keep
    listener-confirmed items. Recurring hum/hiss must be observed separately.
    """
    reviews = reviews or {}
    candidates = []
    for item in issues:
        if item.get('kind') not in SOUND_KINDS or reviews.get(item.get('id')) == 'false':
            continue
        try:
            t = float(item['start'])
        except (KeyError, ValueError, TypeError):
            continue
        if not math.isfinite(t) or t < 0:
            continue
        if start is not None and t < start:
            continue
        if end is not None and t >= end:
            continue
        candidates.append(item)
    candidates.sort(key=lambda i: float(i['start']))

    chosen = []
    for item in candidates:
        kind = item['kind']
        if reviews.get(item.get('id')) == 'fixed':
            chosen.append(item)
        elif kind == 'clipping' and item.get('severity') == 'high':
            chosen.append(item)
        elif kind == 'sound_event' and item.get('subtype') in ACTIONABLE_EVENTS:
            try:
                score = float(item.get('score', 0))
            except (TypeError, ValueError):
                continue
            if math.isfinite(score) and score >= .95:
                chosen.append(item)
        elif kind in ('hum', 'hiss'):
            others = [x for x in candidates if x['kind'] == kind
                      and abs(float(x['start'])-float(item['start'])) >= 50]
            if others and not any(x['kind'] == kind for x in chosen):
                chosen.append(item)
        # One loud syllable can look like a level jump. Do not invent a defect.
    merged = []
    for item in chosen:
        t = float(item['start'])
        kind = item['kind']
        subtype = item.get('subtype', '')
        if any(previous['kind'] == kind
               and previous.get('subtype', '') == subtype
               and t - float(previous['start']) < (90 if kind in ('hum','hiss') else 4)
               for previous in merged):
            continue
        merged.append(item)
    return merged
