"""Conservative, bounded-memory PCM quality checks.

These detectors locate suspicious *signals*, not proof of a recording defect.
Only high-confidence clipping gets the default high priority; all other
findings require listening and appear as review candidates.
"""
from __future__ import annotations

import hashlib
import wave
from pathlib import Path

CLICK_DETECTOR_VERSION = 8


def _issue(kind: str, start: float, end: float, reason: str,
           severity: str = 'review', confidence: str = 'low') -> dict:
    issue = {'kind': kind, 'severity': severity, 'confidence': confidence,
             'start': round(start, 2), 'end': round(end, 2),
             'spoken': '—', 'expected': '—', 'reason': reason}
    issue['id'] = hashlib.sha256(f'{kind}|{start:.2f}|{end:.2f}'.encode()).hexdigest()[:14]
    return issue


def _runs(mask):
    import numpy as np
    changes = np.diff(np.r_[False, mask, False].astype('int8'))
    return zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1))


def detect_clicks_pcm(x, sr: int, inner_start: float, inner_end: float) -> list[dict]:
    """Find sharp, *local* high-frequency anomalies at normal recording levels.

    Does not require clipping / a >0.78 full-scale sample. Analyze ~2.5 ms
    frames of the FIRST and SECOND waveform derivatives. Compare each frame
    with neighboring 70 ms baseline to avoid calling continuous consonant
    energy or steady hiss a click. This produces listening candidates only.
    All thresholds are independent of ASR spelling/Whisper confidence.

    Peak differences are measured across frame boundaries, so clicks on
    chunk/sample boundaries are not systematically missed. 0.08s temporal
    suppression keeps one single pop from becoming multiple Word entries.
    """
    import numpy as np
    from numpy.lib.stride_tricks import sliding_window_view

    sr = int(sr)
    if sr < 8000 or x.size < max(64, int(sr * .015)):
        return []
    size = max(24, int(sr * .0025))
    count = int(x.size // size)
    if count < 10:
        return []
    data = x[:count * size].astype(np.float32, copy=False)
    first = np.abs(np.diff(data, prepend=data[0]))
    second = np.empty_like(data)
    second[0], second[-1] = 0, 0
    second[1:-1] = np.abs(data[1:-1] - .5 * (data[:-2] + data[2:]))
    # A smeared MP3 pop has high slope but may have a small second derivative
    # after 48kHz resampling; a single-sample digital click has both.
    sample_novelty = np.maximum(first * .6, second * 2.0)
    peak = np.max(sample_novelty.reshape(count, size), axis=1)
    radius = max(8, int(.035 * sr / size))
    extended = np.pad(peak, (radius, radius), mode='edge')
    background = np.median(
        sliding_window_view(extended, 2 * radius + 1), axis=1)
    # Strictly local novelty, not a global loudness cutoff: catches pops
    # between syllables as well as over quiet speech.
    denominator = np.maximum(background, .00015)
    contrast = peak / denominator
    # A quiet audiobook may be 20 dB below a normalized recording.
    # Require EXTRA local contrast for weaker impulses instead of rejecting
    # every pop below a single full-scale amplitude threshold. This remains
    # a candidate detector, not proof: reviewers should listen to the crop.
    ordinary = (peak >= .008) & (contrast >= 3.7)
    quiet = (peak >= .0018) & (contrast >= 7.0)
    hits = np.flatnonzero(ordinary | quiet)
    if hits.size == 0:
        return []
    # Collapse multiple frames from the same click/reverb tail, keeping
    # the strongest frame as the timestamp.
    max_gap = max(1, int(.080 * sr / size))
    groups = []
    current = [int(hits[0])]
    for index in hits[1:]:
        index = int(index)
        if index - current[-1] <= max_gap:
            current.append(index)
        else:
            groups.append(current)
            current = [index]
    groups.append(current)
    found = []
    for group in groups:
        idx = max(group, key=lambda i: peak[i])
        # An audible mouth/edit pop is transient. An ordinary consonant burst
        # can contain intense derivatives for 40-100 ms. That sustained
        # acoustic pattern is NOT a single click, regardless of amplitude.
        span = (int(group[-1]) - int(group[0]) + 1) * size / sr
        neighborhood = peak[max(0, idx-8):min(count, idx+9)]
        # Strong spikes should be sparse in +/- 20 ms; repeated peaks every
        # glottal period or a sustained "т/п/к" consonant are less impulsive.
        occupancy = int(np.count_nonzero(neighborhood >= peak[idx] * .33))
        baseline = float(np.median(neighborhood))
        shape = float(peak[idx] / max(.00015, baseline))
        if occupancy > 7 or shape < 2.8:
            continue
        # In real narration a genuine one-sample marker click can overlap
        # consonant transients in a wider 50-100ms GROUP. Rejecting the
        # entire group by span silently loses the strongest pop. Retain the
        # uniquely sharp CENTER only if it has independent evidence of a
        # short isolated impulse; broad/noisy bursts still fail this gate.
        if (span > .045 and not
                (peak[idx] >= .008 and contrast[idx] >= 12
                 and shape >= 7 and occupancy <= 3)):
            continue
        # Sample-accurate peak, not the beginning of a 2.5 ms frame:
        # important for a click exactly at the boundary between two parts.
        offset = int(np.argmax(sample_novelty[idx*size:(idx+1)*size]))
        t = inner_start + (idx * size + offset) / sr
        if not inner_start <= t < inner_end:
            continue
        strong = (peak[idx] >= .018 and contrast[idx] >= 7.0
                  and shape >= 4.5)
        # Never ROUND a near-boundary click FORWARD into the next chunk.
        # The downstream per-chunk owner check is half-open [start,end):
        # t=119.997 must remain 119.99, rather than become 120.00 and
        # disappear from both chunks. Keep centisecond precision in Word.
        from math import floor
        owner_time = floor((t + 1e-8) * 100) / 100
        finding = _issue(
            'click', owner_time, min(inner_end, t + .12),
            'Локальный короткий импульс: возможный щелчок ртом, микрофоном '
            'или монтажный артефакт. Сверьте прослушиванием в наушниках.',
            confidence='medium' if strong else 'low')
        # A true one-sample digital/edit pop can be audible ON TOP OF
        # narration; the flanks are not silent, so pause-only detection
        # inevitably misses it. This is a separate independent waveform
        # signature: a near-needle second-derivative spike, not the
        # sustained broad high-frequency onset of a spoken consonant.
        center = idx * size + offset
        radius_samples = max(8, int(sr*.0015))
        lo = max(1, center-radius_samples)
        hi = min(data.size-1, center+radius_samples+1)
        window_second = second[lo:hi]
        local_max = float(np.max(window_second)) if window_second.size else 0.0
        count_strong = int(np.count_nonzero(
            window_second >= max(.0001, local_max*.30)))
        finding['acoustic_needle_pop'] = bool(
            local_max >= .002 and count_strong <= 5
            and peak[idx] >= .005 and contrast[idx] >= 16
            and shape >= 12)
        finding['acoustic_needle_samples'] = count_strong
        finding['acoustic_contrast'] = round(float(contrast[idx]), 1)
        finding['acoustic_strength'] = round(float(peak[idx]), 4)
        finding['acoustic_shape'] = round(shape, 2)
        # Independent quiet-flank evidence for narrator marker clicks.
        # 250 ms on each side must be quiet compared with the surrounding
        # speech. A strong consonant amid speech cannot pass this gate.
        center = idx * size + offset
        pre = data[max(0,center-int(.35*sr)):max(0,center-int(.10*sr))]
        post = data[min(data.size,center+int(.10*sr)):
                    min(data.size,center+int(.35*sr))]
        context = data[max(0,center-sr):min(data.size,center+sr)]
        if (pre.size >= int(sr*.15) and post.size >= int(sr*.15)
                and context.size >= int(sr*.7)):
            pre_rms = float(np.sqrt(np.mean(pre**2)))
            post_rms = float(np.sqrt(np.mean(post**2)))
            context_rms = float(np.sqrt(np.mean(context**2)))
            quiet_gate = max(.0004, context_rms*.13)
            long_pause = (pre_rms <= quiet_gate and post_rms <= quiet_gate)
            # Narrow 15-100ms quiet pocket near an edit mark. A real mark
            # may occur 140ms before narration resumes, so requiring 350ms
            # on both sides loses it. Both tight flanks must still be quiet;
            # a plosive has strong sustained voice/noise on one side.
            pre_short = data[max(0,center-int(.100*sr)):
                             max(0,center-int(.015*sr))]
            post_short = data[min(data.size,center+int(.015*sr)):
                              min(data.size,center+int(.100*sr))]
            short_pause = False
            if (pre_short.size >= int(sr*.06)
                    and post_short.size >= int(sr*.06)):
                pre_short_rms = float(np.sqrt(np.mean(pre_short**2)))
                post_short_rms = float(np.sqrt(np.mean(post_short**2)))
                short_gate = max(.00025, context_rms*.18)
                short_pause = (pre_short_rms <= short_gate
                               and post_short_rms <= short_gate)
            distinct = bool(
                (long_pause and peak[idx] >= .020
                 and contrast[idx] >= 15 and shape >= 7)
                or (short_pause and peak[idx] >= .004
                    and contrast[idx] >= 18 and shape >= 9
                    and occupancy <= 3))
            finding['acoustic_isolated_marker'] = distinct
            finding['acoustic_quiet_pocket'] = bool(short_pause)
            finding['acoustic_flank_rms'] = [
                round(pre_rms, 5), round(post_rms, 5)]
        else:
            finding['acoustic_isolated_marker'] = False
            finding['acoustic_quiet_pocket'] = False
        finding['click_detector_version'] = CLICK_DETECTOR_VERSION
        found.append(finding)
    return found


def inspect_wav(path: Path, absolute_start: float, inner_start: float, inner_end: float,
                *, click_only: bool = False) -> list[dict]:
    """Analyze a bounded 16k/48k PCM chunk (mono or stereo) in RAM.

    Absolute times are always restricted to [inner_start, inner_end) so that
    overlapping chunks do not yield duplicate findings.
    """
    import numpy as np
    with wave.open(str(path), 'rb') as w:
        channels = w.getnchannels()
        if channels not in (1, 2) or w.getsampwidth() != 2 or w.getframerate() <= 0:
            return []
        sr = w.getframerate()
        a = max(0, int(round((inner_start - absolute_start) * sr)))
        b = min(w.getnframes(), int(round((inner_end - absolute_start) * sr)))
        # Retain 60ms from the surrounding decode overlap: a click exactly
        # on a 20-minute / 120-second cut otherwise loses its leading edge.
        pad = max(1, int(sr * .40))
        click_a = max(0, a - pad)
        click_b = min(w.getnframes(), b + pad)
        w.setpos(click_a)
        click_pcm = np.frombuffer(w.readframes(max(0, click_b-click_a)),
                                  dtype='<i2').astype(np.float32)
        if click_only:
            pcm = None
        else:
            w.setpos(min(a, w.getnframes()))
            pcm = np.frombuffer(w.readframes(max(0, b-a)),
                                dtype='<i2').astype(np.float32)
    # A click present only in one stereo channel may vanish on mono downmix
    # (especially with opposite polarity). Detect on original channels FIRST.
    if click_pcm.size < channels * max(64, int(sr * .015)):
        return []
    click_start = absolute_start + click_a / sr
    samples = click_pcm.reshape((-1, channels))
    raw_candidates = []
    for channel in range(channels):
        found = detect_clicks_pcm(
            samples[:, channel] / 32768.0, sr, click_start,
            absolute_start + click_b / sr)
        for candidate in found:
            if inner_start <= candidate['start'] < inner_end:
                candidate['acoustic_channel'] = channel + 1
                raw_candidates.append(candidate)
    # One physical pop often appears in BOTH channels. Keep only the stronger
    # evidence when times coincide; different nearby clicks remain separate.
    # This never conflates an unrelated narrator word error with a sound.
    clicks = []
    for candidate in sorted(raw_candidates, key=lambda x: (
            x['start'], -x.get('acoustic_strength', 0))):
        matches = [i for i, existing in enumerate(clicks)
                   if abs(existing['start'] - candidate['start']) <= .012]
        if not matches:
            clicks.append(candidate)
        else:
            i = matches[-1]
            current = clicks[i]
            if ((candidate.get('confidence') == 'medium',
                 candidate.get('acoustic_contrast', 0),
                 candidate.get('acoustic_strength', 0)) >
                (current.get('confidence') == 'medium',
                 current.get('acoustic_contrast', 0),
                 current.get('acoustic_strength', 0))):
                clicks[i] = candidate
    if click_only:
        return clicks
    if pcm is None or pcm.size < channels * max(64, int(sr * .015)):
        return clicks
    # Preserve the old mono-only behavior for non-click acoustic statistics,
    # whose established tests and report semantics do not change here.
    pcm = pcm.reshape((-1, channels)).mean(axis=1)
    x = pcm / 32768.0
    found = list(clicks)
    near = np.abs(pcm) >= 32600
    if near.sum() >= max(20, int(x.size * .0025)):
        long = [i for i, j in _runs(near) if j-i >= max(16, int(sr*.002))]
        if long:
            t = inner_start + long[0]/sr
            found.append(_issue('clipping', t, min(inner_end,t+2),
                'Продолжительные отсчёты у предела цифровой шкалы: возможная перегрузка записи. Прослушайте.',
                severity='high', confidence='medium'))
    # FFT only over one-second windows; bounded even for multi-hour projects.
    n = int(sr)
    if x.size < 3*n:
        return found
    windows = x[:(x.size//n)*n].reshape(-1,n)
    rms = np.sqrt(np.mean(windows**2, axis=1))
    # Quiet windows only, not spoken vowels. Silence never counts as hum/noise.
    quiet = np.flatnonzero((rms >= .0015) & (rms <= .045))
    if quiet.size >= 4:
        f = np.fft.rfftfreq(n,1/sr)
        from numpy.fft import rfft
        hum_votes, hiss_votes = [], []
        for wi in quiet[:240]:
            frame = windows[wi] * np.hanning(n)
            power = np.abs(rfft(frame))**2
            total = float(power[(f >= 20) & (f <= 7800)].sum()) + 1e-9
            for mains in (50,60):
                ix = int(np.argmin(np.abs(f-mains)))
                # Local narrowband contrast, plus absolute spectral proportion.
                peak = float(power[ix-1:ix+2].sum())
                baseline = float(power[max(0,ix-9):ix+10].sum()) + 1e-9
                if peak/total > .22 and peak/baseline > .58:
                    hum_votes.append((int(wi),mains))
                    break
            high = float(power[(f>=3800)&(f<7600)].sum())
            low = float(power[(f>=150)&(f<3400)].sum()) + 1e-9
            if high / low > .55 and high/total > .30:
                hiss_votes.append(int(wi))
        if len(hum_votes) >= 3 and len(hum_votes)/len(quiet) >= .45:
            mains = max((50,60), key=lambda p:sum(x==p for _,x in hum_votes))
            t = inner_start + hum_votes[0][0]
            found.append(_issue('hum', t, min(inner_end,t+2),
                 f'В тихих промежутках обнаружена узкополосная составляющая около {mains} Гц: возможный сетевой гул.'))
        if len(hiss_votes) >= 4 and len(hiss_votes)/len(quiet) >= .55:
            t = inner_start + hiss_votes[0]
            found.append(_issue('hiss',t,min(inner_end,t+2),
                 'В паузах высокая доля высокочастотной энергии: возможное шипение или шум.'))
    # Persistent unexpected level jump only, avoid flagging natural syllables.
    if len(rms) >= 6:
        for wi in range(2,len(rms)-2):
            flank = float(np.median(np.r_[rms[wi-2:wi],rms[wi+1:wi+3]]))
            if flank > .004 and rms[wi] > .22 and rms[wi] > flank*9:
                t=inner_start+wi
                found.append(_issue('level_jump',t,min(inner_end,t+1),
                    'Заметный кратковременный скачок уровня. Проверьте, не было ли удара или помехи.'))
                break
    return sorted(found, key=lambda d: (d['start'], d['kind']))
