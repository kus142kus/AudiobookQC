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
MAX_ORDINARY_CLICKS_PER_MINUTE = 3
MAX_FLOODED_CLICKS_PER_MINUTE = 2
MAX_ISOLATED_CLICKS_PER_MINUTE = 6
MAX_GLOBAL_RAW_CLICKS_PER_MINUTE = 8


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
    # The 1,425 transients in a 20-minute book are a failed detector.
    # Ranking the 95 sharpest consonants is not independent confirmation.
    if start is not None and end is not None and end > start:
        seconds = float(end) - float(start)
    elif raw:
        seconds = max(60.0, max(float(x['start']) for x in raw)
                      - min(float(x['start']) for x in raw) + 60.0)
    else:
        seconds = 60.0
    global_flood = (len(raw) >= 40 and len(raw) >
                    MAX_GLOBAL_RAW_CLICKS_PER_MINUTE * max(seconds/60.0, 1.0))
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
        # A genuinely isolated signal with quiet flanks on BOTH sides
        # has extra acoustic evidence beyond derivative peak loudness.
        isolated = (
            item.get('acoustic_isolated_marker') is True and (
                (detector >= 7 and peak >= .004
                 and contrast >= 18 and shape >= 9)
                or (detector == 6 and peak >= .020
                    and contrast >= 15 and shape >= 7)))
        if global_flood or minute in flooded:
            # NEVER promote the top-N strongest speech consonants here.
            acceptable = isolated
            limit = MAX_ISOLATED_CLICKS_PER_MINUTE
        else:
            quiet_distinct = (detector >= 4 and peak >= .0025
                              and contrast >= 15 and shape >= 7)
            # NEW detector v7 never promotes a loud consonant merely
            # because its derivative is sharp. A clean recording can still
            # contain dozens of plosives: raw low density does NOT establish
            # an edit marker. It must pass an independent quiet-pocket gate.
            # Older saved projects retain their legacy review semantics.
            if detector >= 8:
                # A physically narrow edit pop may be overlaid on
                # narration; this independent single-sample signature is
                # only trusted when normal candidate density indicates the
                # broad detector has not confused most speech with pops.
                needle = (item.get('acoustic_needle_pop') is True
                          and peak >= .005 and contrast >= 16
                          and shape >= 12)
                acceptable = isolated or needle
            elif detector >= 7:
                acceptable = isolated
            else:
                acceptable = (isolated or
                              (detector >= 4 and peak >= .020
                               and contrast >= 9 and shape >= 4.5)
                              or quiet_distinct)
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
    unique = {item.get('id', id(item)): item for item in selected}
    selected = sorted(unique.values(), key=lambda x: float(x['start']))
    return selected, {
        'raw': len(raw), 'selected': len(selected),
        'suppressed': max(0, len(raw) - len(selected)),
        'flooded_minutes': len(flooded),
        'global_flood': global_flood,
        'unreliable': bool(flooded) or global_flood,
    }
