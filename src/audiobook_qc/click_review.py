"""Editorial protection from transients falsely classified as mouth clicks.

Audio detection emits hypotheses, not a license to fill a 20-minute Word
report with thousands of plosives. This module is used identically by Word
and the ordinary GUI view. Raw hypotheses remain intact in project JSON for
audit and user-confirmed events always survive the automatic filter.
"""
from __future__ import annotations
from collections import Counter
import math

MAX_RAW_CLICKS_PER_MINUTE = 24
MAX_ORDINARY_CLICKS_PER_MINUTE = 6
MAX_FLOODED_CLICKS_PER_MINUTE = 2
MAX_EXCEPTIONAL_CLICKS_PER_MINUTE = 6


def select_editorial_clicks(issues: list[dict], reviews: dict | None = None,
                            *, start: float | None = None,
                            end: float | None = None) -> tuple[list[dict], dict]:
    reviews = reviews or {}
    raw = []
    for item in issues:
        if item.get('kind') != 'click' or reviews.get(item.get('id')) == 'false':
            continue
        try:
            t = float(item['start'])
        except (ValueError, KeyError, TypeError):
            continue
        if not math.isfinite(t) or t < 0:
            continue
        if (start is not None and t < start) or (end is not None and t >= end):
            continue
        raw.append(item)
    counts = Counter(int(float(item['start']) // 60) for item in raw)
    flooded = {minute for minute, count in counts.items()
               if count > MAX_RAW_CLICKS_PER_MINUTE}
    buckets = {}
    confirmed = []
    for item in raw:
        if reviews.get(item.get('id')) == 'fixed':
            confirmed.append(item)
            continue
        minute = int(float(item['start']) // 60)
        try:
            peak = float(item.get('acoustic_strength', 0))
            contrast = float(item.get('acoustic_contrast', 0))
            shape = float(item.get('acoustic_shape', 0))
            detector = int(item.get('click_detector_version', 0))
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(x) for x in (peak, contrast, shape)):
            continue
        # The old detector could report one ordinary speech consonant every
        # quarter second. No v3 intensity alone is reliable in a flooded
        # minute. A v4 event must have independent impulse-shape evidence.
        # A marker click in a quiet recording may be only 0.007 in
        # derivative strength at -20 dB gain. High LOCAL contrast and
        # impulse sparsity are stronger evidence than a universal loudness
        # floor. Otherwise the detector finds the pop but both Word and GUI
        # silently discard it. Keep strict shape and density protection.
        quiet_distinct = (detector >= 4 and peak >= .0025
                          and contrast >= 15 and shape >= 7)
        if minute in flooded:
            acceptable = ((detector >= 4 and peak >= .035
                           and contrast >= 12 and shape >= 4.5)
                          or (quiet_distinct and contrast >= 18
                              and shape >= 12))
            limit = MAX_FLOODED_CLICKS_PER_MINUTE
        else:
            acceptable = ((detector >= 4 and peak >= .012
                           and contrast >= 7 and shape >= 2.8)
                          or quiet_distinct
                          or (detector == 3 and peak >= .035
                              and contrast >= 11))
            limit = MAX_ORDINARY_CLICKS_PER_MINUTE
        if not acceptable:
            continue
        # Rank independent acoustic evidence; high confidence over soft noise.
        value = contrast * min(peak, .2) * max(shape if detector >= 4 else 1, 1)
        buckets.setdefault(minute, []).append((value, float(item['start']), limit, item))
    selected = list(confirmed)
    for minute, options in buckets.items():
        limit = options[0][2]
        options.sort(key=lambda t: (-t[0], t[1]))
        selected.extend(v[3] for v in options[:limit])
        # Do not silently drop a third or fourth unmistakably sharp edit
        # marker merely because the same minute contains many plosive
        # consonants. Keep a second, much stricter evidence tier with its
        # own bounded cap, so normal speech cannot restore 3,103 pages.
        extra_slots = max(0, MAX_EXCEPTIONAL_CLICKS_PER_MINUTE - limit)
        for _, _, _, item in options[limit:]:
            if extra_slots <= 0:
                break
            if (int(item.get('click_detector_version', 0)) >= 4 and (
                    (float(item.get('acoustic_strength', 0)) >= .075
                     and float(item.get('acoustic_contrast', 0)) >= 17
                     and float(item.get('acoustic_shape', 0)) >= 12)
                    # MP3 smears a digital pop and lowers its local contrast.
                    # Retain loud, exceptionally sharp compressed markers.
                    or (float(item.get('acoustic_strength', 0)) >= .12
                        and float(item.get('acoustic_contrast', 0)) >= 14
                        and float(item.get('acoustic_shape', 0)) >= 14))):
                selected.append(item)
                extra_slots -= 1
    unique = {item.get('id', id(item)): item for item in selected}
    selected = sorted(unique.values(), key=lambda x: float(x['start']))
    return selected, {
        'raw': len(raw), 'selected': len(selected),
        'suppressed': max(0, len(raw) - len(selected)),
        'flooded_minutes': len(flooded),
        'unreliable': bool(flooded),
    }
