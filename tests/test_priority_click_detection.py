"""Regression for narrator's highest-priority request: detect mouth/edit clicks.

Synthetic PCM verifies signal behavior, NOT precision/recall on dad's real MP3.
The full integration covers existing saved projects and both Word scopes.
"""
from pathlib import Path
from unittest.mock import patch
import tempfile
import uuid
import unittest
import wave
import subprocess

import numpy as np
from docx import Document

from audiobook_qc.acoustics import detect_clicks_pcm, inspect_wav
from audiobook_qc.click_review import select_editorial_clicks
from audiobook_qc.report import generate_report, _acoustic_time
from audiobook_qc.desktop_web import review_clip_window, Bridge
from audiobook_qc import worker


RATE = 48000


def samples(seconds=4, rate=RATE):
    t = np.arange(int(rate * seconds)) / rate
    # Voiced narration-like low-frequency signal (not speech recognition).
    return (.14 * np.sin(2 * np.pi * 210 * t) +
            .05 * np.sin(2 * np.pi * 420 * t)).astype(np.float32)


def write_wav(path, x, rate=RATE):
    pcm = (np.clip(x, -.9999, .9999) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as out:
        out.setnchannels(1)
        out.setframerate(rate)
        out.setsampwidth(2)
        out.writeframes(pcm.tobytes())


def read_segment(src, start, duration, target, *, sample_rate=16000, channels=1):
    # Test fixture source is already 48kHz PCM. Audio-only rescan must never
    # request the ASR rate of 16kHz or start a speech model.
    if sample_rate != RATE:
        raise AssertionError('Click rescan unexpectedly requested ASR audio')
    with wave.open(str(src), 'rb') as wav:
        self_rate = wav.getframerate()
        if self_rate != RATE:
            raise AssertionError('Bad synthetic input')
        left = max(0, round(start * RATE))
        count = round(duration * RATE)
        wav.setpos(left)
        raw = wav.readframes(count)
    if channels == 2:
        pcm = np.frombuffer(raw, dtype='<i2')
        raw = np.repeat(pcm[:, None], 2, axis=1).astype('<i2').tobytes()
    with wave.open(str(target), 'wb') as wav:
        wav.setframerate(RATE)
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.writeframes(raw)


def write_stereo_wav(path, left, right, rate=RATE):
    assert len(left) == len(right)
    pcm = (np.clip(np.stack((left, right), axis=-1), -.9999, .9999)
           * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as output:
        output.setnchannels(2)
        output.setframerate(rate)
        output.setsampwidth(2)
        output.writeframes(pcm.tobytes())


class ClickWaveformContract(unittest.TestCase):
    def test_stereo_channels_retain_cancelling_or_one_sided_clicks(self):
        voice = samples(seconds=4)
        left = voice.copy()
        right = voice.copy()
        # First click is anti-phase and disappears COMPLETELY if stereo is
        # converted to mono. Second is on one track only.
        left[int(1.2 * RATE)] += .14
        right[int(1.2 * RATE)] -= .14
        left[int(2.4 * RATE)] += .12
        self.assertFalse(detect_clicks_pcm((left + right) / 2, RATE, 0, 4)
                         and any(abs(x['start'] - 1.2) < .02
                                 for x in detect_clicks_pcm((left + right) / 2, RATE, 0, 4)))
        with tempfile.TemporaryDirectory() as td:
            audio = Path(td) / 'stereo.wav'
            write_stereo_wav(audio, left, right)
            found = inspect_wav(audio, 0, 0, 4, click_only=True)
        self.assertEqual(len(found), 2, found)
        for t in (1.2, 2.4):
            self.assertTrue(any(abs(x['start'] - t) < .015 for x in found), found)

    def test_stereo_shared_click_is_not_double_reported(self):
        voice = samples(seconds=4)
        voice[int(1.7 * RATE)] += .16
        with tempfile.TemporaryDirectory() as td:
            audio = Path(td) / 'same_click_both_tracks.wav'
            write_stereo_wav(audio, voice, voice)
            clicks = inspect_wav(audio, 0, 0, 4, click_only=True)
            regular = inspect_wav(audio, 0, 0, 4)
        self.assertEqual(len(clicks), 1, clicks)
        self.assertEqual(sum(x['kind']=='click' for x in regular), 1)

    def test_clean_stereo_does_not_invent_clicks(self):
        voice = samples(seconds=4)
        with tempfile.TemporaryDirectory() as td:
            audio = Path(td) / 'clean.wav'
            write_stereo_wav(audio, voice, voice*.8)
            self.assertEqual(inspect_wav(audio, 0, 0, 4, click_only=True), [])


    def test_quiet_clicks_during_speech_are_detected_without_clipping(self):
        for rate in (16000, 48000):
            with self.subTest(rate=rate):
                x = samples(seconds=4, rate=rate)
                for pos, magnitude in ((1.2, .10), (2.3, .035)):
                    x[int(pos * rate)] += magnitude
                found = detect_clicks_pcm(x, rate, 0, 4)
                self.assertEqual(len(found), 2, found)
                self.assertTrue(all(x['kind']=='click' for x in found))
                self.assertTrue(all(x['confidence'] in ('medium', 'low') for x in found))
                for pos in (1.2, 2.3):
                    self.assertTrue(any(abs(x['start'] - pos) <= .012
                                        for x in found), found)

    def test_quiet_recording_preserves_click_but_not_clean_voice(self):
        for gain in (.1, .2, 1.0):
            with self.subTest(gain=gain):
                x = samples() * gain
                self.assertFalse(detect_clicks_pcm(x, RATE, 0, 4))
                x[round(1.37 * RATE)] += .035 * gain
                found = detect_clicks_pcm(x, RATE, 0, 4)
                self.assertEqual(len(found), 1, found)
                self.assertAlmostEqual(found[0]['start'], 1.37, delta=.015)
        # Background-only hiss, even at multiple low levels, is not
        # converted into dozens of narrator corrections by the new floor.
        rng = np.random.default_rng(430)
        for sigma in (.001, .003, .009):
            with self.subTest(noise_sigma=sigma):
                noise = rng.normal(0, sigma, RATE * 4).astype(np.float32)
                self.assertFalse(detect_clicks_pcm(noise, RATE, 0, 4))

    def test_real_mp3_codec_does_not_hide_low_gain_click(self):
        # Exercise the actual shipped FFmpeg MP3 decode pipeline. An impulse
        # can become a short smeared waveform after lossy compression.
        # No source recording and no internet/model download needed.
        for gain in (.1, 1.0):
            with self.subTest(gain=gain), tempfile.TemporaryDirectory() as td:
                folder = Path(td)
                sound = samples() * gain
                sound[round(1.37 * RATE)] += .14 * gain
                master = folder / 'master.wav'
                mp3 = folder / 'encoded.mp3'
                quality = folder / 'decoded-48k.wav'
                write_wav(master, sound)
                subprocess.run([worker.get_ffmpeg(), '-hide_banner', '-loglevel',
                                'error', '-y', '-i', str(master), '-codec:a',
                                'libmp3lame', '-qscale:a', '4', str(mp3)],
                               check=True, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE,
                               timeout=40, **worker.quiet_subprocess_kwargs())
                worker.cut_audio(mp3, 0, 4, quality, sample_rate=48000, channels=2)
                found = inspect_wav(quality, 0, 0, 4, click_only=True)
                self.assertTrue(any(abs(x['start'] - 1.37) < .04 for x in found), found)

    def test_encoded_pop_like_smeared_transient_detected_at_48khz(self):
        x = samples()
        rate = RATE
        pos = 1.7
        radius = int(.008 * rate)
        t = np.arange(-radius, radius) / rate
        pulse = .12 * np.sinc(t * 6000) * np.exp(-abs(t) * 500)
        left = int(pos * rate) - radius
        x[left:left+len(pulse)] += pulse.astype(np.float32)
        found = detect_clicks_pcm(x, rate, 0, 4)
        self.assertTrue(any(abs(i['start'] - pos) < .02 for i in found), found)

    def test_normal_voice_tones_noise_and_smooth_plosive_are_not_clicks(self):
        rng = np.random.default_rng(42)
        x = samples(seconds=4)
        self.assertFalse(detect_clicks_pcm(x, RATE, 0, 4))
        noise = rng.normal(0, .009, x.size).astype(np.float32)
        self.assertFalse(detect_clicks_pcm(noise, RATE, 0, 4))
        burst = np.zeros_like(x)
        n = round(.08 * RATE)
        envelope = np.sin(np.linspace(0, np.pi, n)) ** 2
        burst[RATE:RATE+n] = rng.normal(0, .1, n) * envelope
        self.assertFalse(detect_clicks_pcm(burst, RATE, 0, 4))

    def test_real_click_is_not_lost_inside_wide_speech_transient_group(self):
        # Real narration around a marker can have weaker consonant bursts
        # 30ms before and after the edit click. The older 45ms group-span
        # rejection hid the real click rather than inspecting its shape.
        x = samples(seconds=4)
        for t, amplitude in ((1.34, .025), (1.37, .15), (1.40, .025)):
            x[round(t * RATE)] += amplitude
        found = detect_clicks_pcm(x, RATE, 0, 4)
        self.assertTrue(any(abs(x['start'] - 1.37) < .02 for x in found), found)

    def test_marker_in_short_quiet_pocket_before_speech_resumes(self):
        # A marker may be 120 ms before the next sentence: not 350ms of
        # long bilateral silence, but still independent 100ms quiet flanks.
        voice = np.zeros(RATE * 4, dtype=np.float32)
        voice[round(1.37*RATE)] += .12
        phrase = samples(seconds=.6)
        start = round(1.52*RATE)
        voice[start:start+len(phrase)] += phrase
        raw = detect_clicks_pcm(voice, RATE, 0, 4)
        match = [x for x in raw if abs(x['start']-1.37)<.02]
        self.assertEqual(len(match),1,raw)
        self.assertTrue(match[0]['acoustic_isolated_marker'],match[0])
        kept,_ = select_editorial_clicks(raw,start=0,end=4)
        self.assertTrue(any(abs(x['start']-1.37)<.02 for x in kept),kept)

    def test_plosive_followed_by_continuous_voice_is_not_isolated(self):
        voice=samples(seconds=4)
        voice[round(1.37*RATE)] += .12
        hits=detect_clicks_pcm(voice,RATE,0,4)
        self.assertTrue(hits)
        self.assertFalse(any(x.get('acoustic_isolated_marker') for x in hits))
        # Word selection should rely on actual quiet-flank evidence in a
        # busy (plosive flooded) recording, never just derivative loudness.
        noisy=[dict(x,id=f'voice-{i}',start=i*.3,click_detector_version=7)
               for i in range(100) for x in hits[:1]]
        picked,info=select_editorial_clicks(noisy,start=0,end=60)
        self.assertTrue(info['unreliable'])
        self.assertEqual(picked,[])

    def test_overlap_chunks_do_not_duplicate_same_click(self):
        x = np.zeros(RATE * 4, dtype=np.float32)
        x[int(2 * RATE)] = .14
        with tempfile.TemporaryDirectory() as td:
            a = Path(td)/'piece.wav'
            write_wav(a, x)
            first = inspect_wav(a, 0, 0, 2, click_only=True)
            next_part = inspect_wav(a, 0, 2, 4, click_only=True)
        self.assertFalse(first, first)
        self.assertEqual(len(next_part), 1)
        self.assertAlmostEqual(next_part[0]['start'], 2.0, delta=.01)

    def test_click_at_last_milliseconds_of_chunk_is_not_lost(self):
        # A previous rounding-to-nearest-centisecond implementation would
        # turn 1.997s into 2.00s, then both chunk ownership checks discard it.
        x = np.zeros(RATE * 4, dtype=np.float32)
        x[int(1.997 * RATE)] = .14
        with tempfile.TemporaryDirectory() as td:
            audio = Path(td)/'boundary.wav'
            write_wav(audio, x)
            first = inspect_wav(audio, 0, 0, 2, click_only=True)
            second = inspect_wav(audio, 0, 2, 4, click_only=True)
        self.assertEqual(len(first), 1, first)
        self.assertEqual(second, [])
        self.assertLess(first[0]['start'], 2.0)
        self.assertGreater(first[0]['start'], 1.98)

    def test_centisecond_time_precision_and_short_click_player(self):
        self.assertEqual(_acoustic_time(65.37), '00:01:05.37')
        start, length = review_clip_window(
            {'kind':'click','start':65.37,'end':65.49}, 200)
        self.assertGreaterEqual(start, 62)
        self.assertLess(length, 13)
        self.assertLess(start, 65.37)


class ClickWordAndOldProjectContract(unittest.TestCase):
    def test_main_word_must_include_clicks_before_textual_candidates(self):
        strong = {'kind':'click','id':'click-1','start':41.37,'end':41.49,
                  'severity':'review','confidence':'medium',
                  'click_detector_version':4,
                  'acoustic_contrast':18.0,'acoustic_strength':.12,
                  'acoustic_shape':5.0,
                  'reason':'Возможный короткий щелчок','spoken':'—','expected':'—'}
        weak = dict(strong, id='click-2',start=42.2,end=42.32,confidence='low',
                    acoustic_contrast=4,acoustic_strength=.007,
                    acoustic_shape=1.1)
        lexical = {'kind':'replacement','id':'word-1','start':50,'end':51,
                   'expected':'вошёл','spoken':'вышел','severity':'high',
                   'rechecked':True,'dual_checked':True,'dual_confirmed':True}
        project={'audio_name':'book.wav','text_name':'book.docx',
                 'report_policy':'dual-gigaam','verification_mode':'thorough',
                 'duration':100}
        with tempfile.TemporaryDirectory() as td:
            main=Path(td)/'primary.docx'
            full=Path(td)/'full.docx'
            generate_report(main,project,[strong,weak,lexical],0,100,scope='essential')
            generate_report(full,project,[strong,weak,lexical],0,100,scope='full')
            d=Document(main)
            alltext=' '.join(t.text for p in d.paragraphs for t in p.runs)
            alltext+=' '.join(c.text for t in d.tables for r in t.rows for c in r.cells)
            self.assertIn('ЗВУК: ВОЗМОЖНЫЕ ЩЕЛЧКИ',alltext)
            self.assertIn('00:00:41.37',alltext)
            self.assertNotIn('00:00:42.20',alltext)
            self.assertIn('вошёл',alltext)
            self.assertEqual(sum('Возможный щелчок' in c.text
                          for t in d.tables for r in t.rows for c in r.cells),1)
            raw=' '.join(c.text for t in Document(full).tables
                         for r in t.rows for c in r.cells)
            self.assertNotIn('00:00:42.20',raw)
            headings=[p.text for p in d.paragraphs]
            self.assertLess(next(i for i,s in enumerate(headings) if 'ЩЕЛЧКИ' in s),
                            next(i for i,s in enumerate(headings) if 'замены' in s))

    def test_speech_transient_flood_can_never_create_hundreds_of_word_pages(self):
        # Real father beta7 report: 3,103 click hypotheses in 20min,
        # 346 pages. Generic density test; unrelated books must work too.
        clicks=[{'id':f'noise-{i}', 'kind':'click',
                 'start':i*1200/3103., 'end':i*1200/3103.+.10,
                 'severity':'review','confidence':'medium',
                 'acoustic_contrast':8.5,'acoustic_strength':.03,
                 'click_detector_version':3}
                for i in range(3103)]
        replacement={'id':'real-reading','kind':'replacement',
                     'start':347,'end':348,'expected':'важность',
                     'spoken':'важная','severity':'high','rechecked':True,
                     'dual_confirmed':True,'dual_checked':True}
        chosen, summary=select_editorial_clicks(clicks, start=0,end=1200)
        self.assertEqual(len(chosen),0)
        self.assertEqual(summary['raw'],3103)
        self.assertTrue(summary['unreliable'])
        with tempfile.TemporaryDirectory() as td:
            for scope in ('essential','full'):
                output=Path(td)/(scope+'.docx')
                generate_report(output,{
                    'audio_name':'book.mp3','text_name':'book.docx',
                    'report_policy':'dual-gigaam'
                },clicks+[replacement],0,1200,scope=scope)
                doc=Document(output)
                content=' '.join(p.text for p in doc.paragraphs)
                cells=' '.join(c.text for t in doc.tables
                               for r in t.rows for c in r.cells)
                self.assertIn('ПОИСК',content.upper())
                self.assertIn('3'+'103',content)
                self.assertIn('важность',cells)
                self.assertLess(sum(len(t.rows) for t in doc.tables),15)
                self.assertNotIn('Возможный щелчок',cells)
        # Human-confirmed real pops survive a flooded detector.
        allowed,_=select_editorial_clicks(clicks,{
            'noise-4':'fixed'
        },start=0,end=1200)
        self.assertEqual([x['id'] for x in allowed],['noise-4'])

    def test_loud_speech_transients_are_not_assumed_markers_in_flood(self):
        # Beta 8 called up to six high-energy consonants per minute edits.
        raw = [{'kind':'click','id':f'speech-{i}','start':i+.12,
                'click_detector_version':6,'acoustic_strength':.15,
                'acoustic_contrast':34,'acoustic_shape':28}
               for i in range(40)]
        selected, info = select_editorial_clicks(raw,start=0,end=60)
        self.assertTrue(info['unreliable'])
        self.assertEqual(selected,[],info)

    def test_physically_isolated_marker_survives_speech_flood(self):
        raw = [{'kind':'click','id':f'speech-{i}','start':i+.12,
                'click_detector_version':6,'acoustic_strength':.12,
                'acoustic_contrast':30,'acoustic_shape':20}
               for i in range(40)]
        raw.append({'kind':'click','id':'isolated','start':33.33,
                    'click_detector_version':6,'acoustic_strength':.12,
                    'acoustic_contrast':30,'acoustic_shape':20,
                    'acoustic_isolated_marker':True})
        selected, info=select_editorial_clicks(raw,start=0,end=60)
        self.assertTrue(info['unreliable'])
        self.assertEqual([x['id'] for x in selected],['isolated'])

    def test_raw_waveform_measures_silence_on_both_sides(self):
        voice=samples(seconds=4)
        voice[round(.8*RATE):round(1.7*RATE)]=0
        voice[round(1.2*RATE)] += .16
        selected=[x for x in detect_clicks_pcm(voice,RATE,0,4)
                  if abs(x['start']-1.2)<.015]
        self.assertEqual(len(selected),1,selected)
        self.assertTrue(selected[0]['acoustic_isolated_marker'])
        crowded=samples(seconds=4)
        crowded[round(1.2*RATE)]+=.16
        sounds=[x for x in detect_clicks_pcm(crowded,RATE,0,4)
                if abs(x['start']-1.2)<.015]
        self.assertEqual(len(sounds),1,sounds)
        self.assertFalse(sounds[0]['acoustic_isolated_marker'])

    def test_1425_transients_do_not_become_95_word_clicks(self):
        # Reproduces scale of the father's actual 12-page Beta 8 Word,
        # without pretending synthetic speech is listening-annotated truth.
        raw=[{'kind':'click','id':f'consonant-{i}',
              'start':i*1200/1425+0.07,
              'click_detector_version':6,
              'acoustic_strength':.14 if i%15==0 else .03,
              'acoustic_contrast':30 if i%15==0 else 8,
              'acoustic_shape':18 if i%15==0 else 4}
             for i in range(1425)]
        selected, quality=select_editorial_clicks(raw,start=0,end=1200)
        self.assertEqual(selected,[])
        self.assertEqual(quality['raw'],1425)
        self.assertTrue(quality['unreliable'])
        reading={'kind':'replacement','id':'real-reading','start':347,
                 'end':348,'expected':'важность','spoken':'важная',
                 'severity':'high','rechecked':True,'dual_checked':True,
                 'dual_confirmed':True}
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/'primary.docx'
            generate_report(out,{
                'audio_name':'book.mp3','text_name':'book.docx',
                'report_policy':'dual-gigaam'},raw+[reading],0,1200,
                scope='essential')
            document=Document(out)
            cells=' '.join(cell.text for table in document.tables
                           for row in table.rows for cell in row.cells)
            self.assertNotIn('Возможный щелчок',cells)
            self.assertIn('важность',cells)
            self.assertLess(sum(len(t.rows) for t in document.tables),10)
            summary=' '.join(p.text for p in document.paragraphs)
            self.assertIn('1425',summary)

    def test_human_confirmed_click_survives_detector_flood(self):
        raw=[{'kind':'click','id':f'speech-{i}','start':i*.20,
              'click_detector_version':5,'acoustic_strength':.18,
              'acoustic_contrast':25,'acoustic_shape':16} for i in range(100)]
        selected, info=select_editorial_clicks(
            raw,{'speech-7':'fixed'},start=0,end=60)
        self.assertTrue(info['unreliable'])
        self.assertEqual([x['id'] for x in selected],['speech-7'])

    def test_v7_sparse_loud_consonants_cannot_fill_word_without_pause_evidence(self):
        # A low-density recording is not automatically clean: five strong
        # plosives over 20 minutes are still not editing markers.
        raw=[{'kind':'click','id':f'consonant-{i}', 'start':i*200.,
              'click_detector_version':7,
              'acoustic_strength':.18,'acoustic_contrast':35,
              'acoustic_shape':22,'acoustic_isolated_marker':False}
             for i in range(5)]
        selected,quality=select_editorial_clicks(raw,start=0,end=1200)
        self.assertFalse(quality['unreliable'])
        self.assertEqual(selected,[],selected)
        raw.append({'kind':'click','id':'actual-silent-marker','start':940.,
                    'click_detector_version':7,
                    'acoustic_strength':.042,'acoustic_contrast':26,
                    'acoustic_shape':15,'acoustic_isolated_marker':True})
        selected,_=select_editorial_clicks(raw,start=0,end=1200)
        self.assertEqual([x['id'] for x in selected],
                         ['actual-silent-marker'])

    def test_overlaid_digital_pop_has_narrow_second_derivative_evidence(self):
        voice=samples(seconds=4)
        voice[round(1.37*RATE)] += .14
        found=detect_clicks_pcm(voice,RATE,0,4)
        self.assertEqual(len(found),1,found)
        self.assertFalse(found[0]['acoustic_isolated_marker'])
        self.assertTrue(found[0]['acoustic_needle_pop'],found)
        selected,quality=select_editorial_clicks(found,start=0,end=4)
        self.assertEqual(len(selected),1,(found,quality))

    def test_v8_narrow_signature_is_never_an_unbounded_speech_flood_bypass(self):
        raw=[{'kind':'click','id':f'speech-{i}', 'start':i*.20,
              'click_detector_version':8,
              'acoustic_strength':.10, 'acoustic_contrast':25,
              'acoustic_shape':22, 'acoustic_needle_pop':True,
              'acoustic_isolated_marker':False}
             for i in range(100)]
        selected,quality=select_editorial_clicks(raw,start=0,end=60)
        self.assertTrue(quality['unreliable'])
        self.assertEqual(selected,[],selected)

    def test_normal_recording_keeps_credible_clicks_only(self):
        events=[
            {'id':'real', 'kind':'click', 'start':34.2,
             'click_detector_version':4,'acoustic_strength':.10,
             'acoustic_contrast':18.0,'acoustic_shape':5.0},
            {'id':'plosive','kind':'click','start':34.7,
             'click_detector_version':4,'acoustic_strength':.07,
             'acoustic_contrast':5.0,'acoustic_shape':1.2}
        ]
        kept,info=select_editorial_clicks(events,start=0,end=60)
        self.assertEqual([x['id'] for x in kept],['real'])
        self.assertEqual(info['suppressed'],1)
        self.assertFalse(info['unreliable'])

    def test_quiet_narrator_marker_reaches_word_and_gui_filter(self):
        # The detector already catches -20 dB clicks. Its selection stage
        # must not suppress them just because their ABSOLUTE level is low.
        quiet = samples(seconds=4) * .1
        quiet[round(1.37 * RATE)] += .0035
        raw = detect_clicks_pcm(quiet, RATE, 0, 4)
        self.assertEqual(len(raw), 1, raw)
        kept, quality = select_editorial_clicks(raw, start=0, end=4)
        self.assertEqual(len(kept), 1, (raw, quality))
        self.assertAlmostEqual(kept[0]['start'], 1.37, delta=.015)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)/'quiet-marker.docx'
            generate_report(out, {
                'audio_name':'quiet.wav', 'text_name':'book.docx',
                'report_policy':'dual-gigaam'
            },raw,0,4,scope='essential')
            body=' '.join(c.text for t in Document(out).tables
                          for row in t.rows for c in row.cells)
            self.assertIn('Возможный щелчок',body)
            self.assertIn('00:00:01.37',body)

    def test_quiet_routine_noise_is_not_promoted_by_a_new_low_floor(self):
        events = [
            {'id':'quiet-marker','kind':'click','start':3.3,
             'click_detector_version':4,'acoustic_strength':.007,
             'acoustic_contrast':18,'acoustic_shape':15},
            {'id':'ordinary-noise','kind':'click','start':4.3,
             'click_detector_version':4,'acoustic_strength':.007,
             'acoustic_contrast':8,'acoustic_shape':3},
        ]
        kept, _ = select_editorial_clicks(events)
        self.assertEqual([x['id'] for x in kept], ['quiet-marker'])

    def test_existing_completed_project_exports_are_rebuilt_once_from_saved_json(self):
        # Father's 346-page Beta7 DOCX must NOT remain the default Word
        # after upgrading. No MP3, Whisper, ASR or manual patch is needed.
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            pid=uuid.uuid4().hex
            base=root/'projects'/pid
            (base/'parts').mkdir(parents=True)
            (base/'reports').mkdir()
            (base/'chunks').mkdir()
            clicks=[{'id':f'v3-plosive-{i}','kind':'click',
                     'start':i*.24,'end':i*.24+.1,
                     'acoustic_contrast':8,'acoustic_strength':.025,
                     'click_detector_version':3}
                    for i in range(250)]
            real={'id':'real-words','kind':'replacement',
                  'start':30.,'end':31.,'expected':'важность',
                  'spoken':'важная','rechecked':True,'severity':'high',
                  'dual_confirmed':True,'dual_checked':True}
            job={'id':pid,'status':'completed','duration':60.,
                 'audio_name':'book.mp3','text_name':'book.docx',
                 'report_policy':'dual-gigaam','verification_mode':'thorough',
                 'parts':[{'index':1,'start':0.,'end':60.,'status':'done'}]}
            with patch.object(worker,'ROOT',root):
                worker.save_job(job)
                worker.write_json(base/'parts'/'part-001.json',
                                  {'issues':clicks+[real]})
                stale=base/'reports'/'Часть_001.docx'
                stale.write_bytes(b'old-report-do-not-reuse')
                self.assertTrue(worker.ensure_report_filter_current(pid))
                out=Document(stale)
                body=' '.join(c.text for t in out.tables
                              for row in t.rows for c in row.cells)
                headings=' '.join(p.text for p in out.paragraphs)
                self.assertNotIn('Возможный щелчок',body)
                self.assertIn('важность',body)
                self.assertIn('250',headings)
                self.assertLess(sum(len(t.rows) for t in out.tables),14)
                self.assertEqual(len(worker.all_issues(pid)),251)
                self.assertEqual(
                    worker.load_job(pid)['report_filter_version'],6)
                self.assertFalse(worker.ensure_report_filter_current(pid))

    def test_revisit_existing_project_keeps_words_but_refreshes_clicks(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            pid=uuid.uuid4().hex
            base=root/'projects'/pid
            (base/'inputs').mkdir(parents=True)
            (base/'parts').mkdir()
            (base/'chunks').mkdir()
            x=samples(seconds=3)
            x[int(.8*RATE)] += .14
            x[int(2.2*RATE)] += .07
            write_wav(base/'inputs'/'audio.wav',x)
            original={'kind':'replacement','id':'word-original',
                      'start':.5,'end':.7,'severity':'high',
                      'expected':'шёл','spoken':'ехал',
                      'rechecked':True,'dual_confirmed':True}
            stale={'kind':'click','id':'old-click','start':1.4,'end':1.5,
                   'severity':'review','confidence':'low'}
            job={'id':pid,'audio_stored':'audio.wav','text_stored':'book.docx',
                 'audio_name':'book.wav','text_name':'book.docx',
                 'report_policy':'dual-gigaam','verification_mode':'thorough',
                 'status':'completed','duration':3.0,'message':'Готово',
                 'parts':[{'index':1,'start':0,'end':1.5,'status':'done'},
                          {'index':2,'start':1.5,'end':3,'status':'done'}]}
            with (patch.object(worker,'ROOT',root),
                  patch.object(worker,'cut_audio',side_effect=read_segment),
                  patch.object(worker,'load_model',side_effect=AssertionError('ASR must not run'))):
                worker.save_job(job)
                for part in job['parts']:
                    i=part['index']
                    worker.write_json(base/'parts'/f'part-{i:03d}.json',
                                      {'issues': [original,stale] if i==1 else []})
                    worker.write_json(base/'chunks'/f'p{i:03d}_c000.json',
                                      {'start':part['start'],'end':part['end'],
                                       'words':[],'acoustic':[stale]})
                # Simulate the power-loss bug from older builds: one
                # checkpoint is unreadable, yet finished part and ORIGINAL
                # audiobook remain intact. Rechecking clicks must not fail.
                (base/'chunks'/'p002_c000.json').write_text('{broken', encoding='utf-8')
                result=worker.rescan_clicks(pid)
                self.assertEqual(result['click_candidates'],2)
                all_issues=worker.all_issues(pid)
                self.assertEqual(sum(x['kind']=='click' for x in all_issues),2)
                self.assertTrue(any(x.get('id')=='word-original' for x in all_issues))
                self.assertFalse(any(x.get('id')=='old-click' for x in all_issues))
                self.assertEqual(worker.load_job(pid)['click_rescan_status'],'done')
                self.assertTrue((base/'reports'/'Полный_отчёт.docx').exists())
                summary=Bridge().get_project(pid)
                self.assertEqual(summary['click_count'],2)
                self.assertEqual(summary['issues'][0]['kind'],'click')
                self.assertIn('.',summary['issues'][0]['time'])
                self.assertEqual(sum('click' in x.get('kind','') for x in summary['issues']),2)


if __name__=='__main__':
    unittest.main()
