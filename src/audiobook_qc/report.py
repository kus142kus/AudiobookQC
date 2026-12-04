"""High-legibility, printer-friendly Word reports for audiobook editorial QC.

This module presents *candidates for listening*, not proven narrator mistakes.
Source alignment / verified filtering happens in analysis and generate_report.
All important information remains in each part's saved JSON/CSV data.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
import uuid

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .analysis import (fmt_time, effective_severity, low_value_difference,
                       close_inflection_candidate, chapter_heading_candidate, tokenize, normalize,
                       high_impact_unconfirmed, high_impact_word_contrast)
from .click_review import select_editorial_clicks
from .sound_review import select_actionable_sounds

CATEGORIES = {
    'repeat': 'Повтор / дубль', 'omission': 'Пропуск текста',
    'replacement': 'Возможная оговорка', 'extra': 'Лишняя фраза',
    'manual': 'Ошибка, добавленная слушателем',
    'uncertain': 'Проверить вручную', 'profanity': 'Возможная бранная реплика',
    'clipping': 'Возможная перегрузка', 'sound_event': 'Возможный посторонний звук',
    'hum': 'Возможный гул', 'hiss': 'Шипение или фон',
    'click': 'Возможный щелчок', 'level_jump': 'Перепад громкости',
    'stress': 'Возможное ударение', 'intonation': 'Возможная интонация',
}
C = {
    'navy': '18314B', 'blue': '1E5B92', 'text': '1E2F3F',
    'muted': '536577', 'rule': 'AEBECC', 'soft': 'E0E8EF',
    'stripe': 'F3F7FA', 'white': 'FFFFFF', 'amber': 'FFF2DB',
    'amber_text': '855116', 'green': '21644E', 'pale': 'E8F1F7',
}
ADVISORY_KINDS = {
    'clipping', 'sound_event', 'hum', 'hiss', 'click',
    'level_jump', 'stress', 'intonation',
}
READING_KINDS = {'replacement', 'omission', 'extra', 'repeat'}


def _font(run, size=10, *, bold=False, color='text'):
    run.font.name = 'Arial'
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor.from_string(C.get(color, color))
    return run


def _shade(cell, color):
    tcpr = cell._tc.get_or_add_tcPr()
    sh = tcpr.find(qn('w:shd'))
    if sh is None:
        sh = OxmlElement('w:shd')
        tcpr.append(sh)
    sh.set(qn('w:fill'), C.get(color, color))


def _borders(table, color='rule', outer=8, inner=6):
    """Visible grid on both screen and paper, even after editing in Word."""
    pr = table._tbl.tblPr
    old = pr.find(qn('w:tblBorders'))
    if old is not None:
        pr.remove(old)
    b = OxmlElement('w:tblBorders')
    for edge in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        line = OxmlElement('w:' + edge)
        line.set(qn('w:val'), 'single')
        line.set(qn('w:color'), C.get(color, color))
        line.set(qn('w:sz'), str(outer if edge in ('top','left','bottom','right') else inner))
        b.append(line)
    pr.append(b)


def _margins(cell, top=130, start=140, bottom=130, end=140):
    tcpr = cell._tc.get_or_add_tcPr()
    m = tcpr.find(qn('w:tcMar'))
    if m is None:
        m = OxmlElement('w:tcMar')
        tcpr.append(m)
    for key, val in [('top', top), ('start', start), ('bottom', bottom), ('end', end)]:
        tag = qn('w:' + key)
        el = m.find(tag)
        if el is None:
            el = OxmlElement('w:' + key)
            m.append(el)
        el.set(qn('w:w'), str(val))
        el.set(qn('w:type'), 'dxa')


def _nosplit(row):
    trpr = row._tr.get_or_add_trPr()
    if trpr.find(qn('w:cantSplit')) is None:
        trpr.append(OxmlElement('w:cantSplit'))


def _repeat_header(row):
    trpr = row._tr.get_or_add_trPr()
    if trpr.find(qn('w:tblHeader')) is None:
        h = OxmlElement('w:tblHeader')
        h.set(qn('w:val'), 'true')
        trpr.append(h)


def _brief(value, limit=155):
    value = re.sub(r'\s+', ' ', str(value or '—')).strip()
    return value if len(value) <= limit else value[:limit - 1].rstrip() + '…'


def _p(container, text, size=9.5, *, color='text', bold=False, before=0, after=0, keep=False):
    p = container.add_paragraph()
    p.paragraph_format.space_before = Pt(before)
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.line_spacing = 1.15
    p.paragraph_format.keep_with_next = keep
    _font(p.add_run(str(text)), size, bold=bold, color=color)
    return p


def _cell(cell, text, *, size=9.7, bold=False, color='text', bg=None,
          preserve_full_text=False):
    cell.text = ''
    _margins(cell)
    if bg:
        _shade(cell, bg)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.14
    # Keep narrow Word tables readable, but ALWAYS supply the complete
    # manuscript and ASR strings in a separate section when they exceed
    # this table-cell preview. Never erase a long narrator correction.
    visible = _brief(text, 220) if preserve_full_text else _brief(text)
    _font(p.add_run(visible), size, bold=bold, color=color)
    return p


def _extra(cell, text, *, size=8.3, color='muted', before=4, bold=False):
    p = cell.add_paragraph()
    p.paragraph_format.space_before = Pt(before)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.14
    _font(p.add_run(_brief(text, 190)), size, color=color, bold=bold)
    return p


def _section(doc, title, number):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(15)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.keep_with_next = True
    _font(p.add_run(f'{number:02d}  '), 11.2, bold=True, color='blue')
    _font(p.add_run(title), 11.2, bold=True, color='navy')


def _editorial_variant(item):
    a = ' '.join((item.get('spoken') or '').lower().split())
    b = ' '.join((item.get('expected') or '').lower().split())
    return item.get('kind') == 'replacement' and {a, b} in (
        {'мной', 'мною'}, {'тобой', 'тобою'}, {'ей', 'ею'})


def _status(review):
    return {'fixed': 'Исправлено', 'false': 'Не ошибка',
            'todo': 'Не проверено'}.get(review, 'Не проверено')


def _action(item):
    kind = item.get('kind')
    if _editorial_variant(item):
        return 'Редакционный вариант. Сверить требования к дословности.'
    if kind == 'manual':
        return 'Подтверждено слушателем вручную. Исправить по исходному тексту.'
    if kind == 'repeat':
        return 'Возможный повтор. Прослушать начало и конец фрагмента.'
    if kind == 'omission':
        if item.get('boundary_candidate'):
            return 'Граница записи: обязательно сверить с началом или концом рукописи. НЕ доказанная ошибка.'
        return 'Возможный пропуск. Проверить соседние предложения.'
    if kind == 'extra':
        return 'Лишние слова? Прослушать вместе с контекстом.'
    if kind == 'profanity':
        return 'Возможная реплика вне текста. Проверить на слух.'
    return 'Сравнить с рукописью и прослушать фрагмент.'


def _event_explanation(item):
    text = re.sub(r'\s+', ' ', (item.get('reason') or '').strip())
    if not text:
        text = 'Прослушать участок и проверить, присутствует ли дефект.'
    return _brief(text, 170)


def _new_table(doc, headers, widths):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = 'Table Grid'
    t.autofit = False
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for col, w in zip(t.columns, widths):
        col.width = Cm(w)
    _borders(t)
    head = t.rows[0]
    _repeat_header(head)
    _nosplit(head)
    for i, (txt, width) in enumerate(zip(headers, widths)):
        c = head.cells[i]
        c.width = Cm(width)
        _cell(c, txt, size=8.6, color='white', bold=True, bg='navy')
    return t


def _append_reading(table, item, no):
    row = table.add_row()
    _nosplit(row)
    widths = (2.2, 4.4, 4.4, 6.3)
    tint = 'white' if no % 2 else 'stripe'
    for cell, width in zip(row.cells, widths):
        cell.width = Cm(width)
        _shade(cell, tint)
    _cell(row.cells[0], f'{no:02d}  /  {fmt_time(item.get("start", 0))}',
          size=9.1, bold=True, color='blue')
    _cell(row.cells[1], item.get('expected') or '—', size=10, bold=True,
          preserve_full_text=True)
    _cell(row.cells[2], item.get('spoken') or '—', size=10, bold=True,
          preserve_full_text=True)
    _cell(row.cells[3], CATEGORIES.get(item.get('kind'), 'Расхождение'),
          size=9.3, bold=True, color='navy')
    _extra(row.cells[3], _action(item), size=8.5)
    if item.get('book_context'):
        _extra(row.cells[3], 'Контекст из рукописи: ' + _brief(item['book_context'], 300), size=8.0, before=5)
    if item.get('review') in (None, 'todo'):
        _extra(row.cells[3], '□ Исправить    □ Не ошибка    □ Позже', size=8.2, before=6)
    else:
        _extra(row.cells[3], 'Отметка: ' + _status(item.get('review')),
               size=8.6, color='green', bold=True, before=6)


def _acoustic_time(seconds: float) -> str:
    """Hundredth-second click locator; whole seconds are not precise enough."""
    ticks = max(0, int(float(seconds) * 100 + .5))
    return f"{ticks//360000:02}:{(ticks//6000)%60:02}:{(ticks//100)%60:02}.{ticks%100:02}"


def _append_advisory(table, item, no):
    row = table.add_row()
    _nosplit(row)
    widths = (2.2, 4.5, 10.6)
    tint = 'white' if no % 2 else 'stripe'
    for cell, width in zip(row.cells, widths):
        cell.width = Cm(width)
        _shade(cell, tint)
    _cell(row.cells[0], f'{no:02d}  /  {_acoustic_time(item.get("start",0)) if item.get("kind") == "click" else fmt_time(item.get("start",0))}',
          size=9.1, bold=True, color='blue')
    _cell(row.cells[1], CATEGORIES.get(item.get('kind'), 'Проверить звук'),
          size=9.6, bold=True)
    _cell(row.cells[2],
          ('Короткий импульс, похожий на метку для монтажа.'
           if item.get('kind') == 'click' else _event_explanation(item)), size=8.8)
    if item.get('kind') == 'stress':
        _extra(row.cells[2],
               'По рукописи: ' + str(item.get('expected', '—')) +
               ' · Распознано: ' + str(item.get('spoken', '—')),
               size=8.7, before=5)
    if item.get('kind') == 'click':
        _extra(row.cells[2], 'Прослушать несколько секунд вокруг таймкода.',
               size=8.1, color='amber_text', before=3)
    if item.get('kind') != 'click':
        _extra(row.cells[2], 'Не подтверждено — прослушать.',
               size=8.2, color='amber_text', bold=True, before=4)
    if item.get('review') == 'false':
        _extra(row.cells[2], 'Отметка: не ошибка', size=8.2, color='green', before=4)
    elif item.get('review') == 'fixed':
        _extra(row.cells[2], 'Отметка: исправлено', size=8.2, color='green', before=4)
    else:
        _extra(row.cells[2], '□ Исправить    □ Не ошибка    □ Позже',
               size=8.1, before=4)


def _append_compact_finding(table, item: dict, no: int) -> None:
    """One chronological editing row for both verified reading and audio.

    This is deliberately separate from the legacy diagnostic layout.
    Neither ASR hypotheses nor sound-classifier guesses are called proven.
    """
    row = table.add_row()
    _nosplit(row)
    for cell, width in zip(row.cells, (2.2, 4.4, 4.4, 6.3)):
        cell.width = Cm(width)
        _shade(cell, 'white' if no % 2 else 'stripe')
    kind = item.get('kind', '')
    audio = kind in ADVISORY_KINDS
    stamp = (_acoustic_time(item.get('start', 0))
             if kind == 'click' else fmt_time(item.get('start', 0)))
    _cell(row.cells[0], f'{no:02d} / {stamp}', size=9.0,
          color='blue', bold=True)
    if audio:
        _cell(row.cells[1], '—', size=9.2)
        _cell(row.cells[2], CATEGORIES.get(kind, 'Проверить звук'),
              size=9.1, bold=True)
        action = ('Прослушать короткий импульс в контексте. Возможная метка.'
                  if kind == 'click' else
                  _event_explanation(item))
        _cell(row.cells[3], 'Звук · возможный дефект', size=9.1,
              color='navy', bold=True)
        _extra(row.cells[3], action, size=8.4)
    else:
        _cell(row.cells[1], item.get('expected') or '—', size=9.6,
              bold=True, preserve_full_text=True)
        _cell(row.cells[2], item.get('spoken') or '—', size=9.6,
              bold=True, preserve_full_text=True)
        unconfirmed = bool(item.get('_needs_listening'))
        _cell(row.cells[3],
              ('Проверить на слух · не подтверждено' if unconfirmed else
               CATEGORIES.get(kind, 'Расхождение')),
              size=9.0, color='navy', bold=True)
        _extra(row.cells[3],
               ('Возможное важное расхождение. Сверить рукопись и аудио.'
                if unconfirmed else _action(item)), size=8.4)
    status = item.get('review', 'todo')
    if status in ('fixed', 'false'):
        _extra(row.cells[3], 'Отметка: ' + _status(status),
               size=8.1, color='green', before=3)
    else:
        _extra(row.cells[3], '□ Исправить    □ Не ошибка',
               size=8.0, before=3)


def _build_doc(title: str, subtitle: str, rows: list[dict], metadata: dict,
               advisory: list[dict] | None = None,
               needs_listening: list[dict] | None = None,
               all_review_details: bool = False) -> Document:
    d = Document()
    sec = d.sections[0]
    sec.page_height, sec.page_width = Cm(29.7), Cm(21)
    sec.left_margin = sec.right_margin = Cm(1.85)
    sec.top_margin, sec.bottom_margin = Cm(1.75), Cm(1.65)
    sec.header_distance, sec.footer_distance = Cm(.8), Cm(.85)

    normal = d.styles['Normal']
    normal.font.name = 'Arial'
    normal.font.size = Pt(9.5)
    normal.font.color.rgb = RGBColor.from_string(C['text'])
    normal.paragraph_format.space_after = Pt(0)

    head = sec.header.paragraphs[0]
    head.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _font(head.add_run('AUDIOBOOK QC  ·  ПРОВЕРКА ОЗВУЧКИ'), 7.8,
          bold=True, color='muted')
    _p(d, title, 18, color='navy', bold=True, after=2)
    _p(d, subtitle, 10.1, color='blue', bold=True, after=11)

    # Clear, bordered metadata block: no cramped inline labels.
    meta = _new_table(d, ('АУДИО', 'РУКОПИСЬ', 'ДИАПАЗОН'), (5.7, 5.7, 5.9))
    mrow = meta.add_row()
    _nosplit(mrow)
    for c, w in zip(mrow.cells, (5.7, 5.7, 5.9)):
        c.width = Cm(w)
    _cell(mrow.cells[0], metadata.get('audio_name', '—'), size=9, bold=True, bg='stripe')
    _cell(mrow.cells[1], metadata.get('text_name', '—'), size=9, bold=True, bg='stripe')
    _cell(mrow.cells[2], metadata.get('range', ''), size=9, bold=True, bg='stripe')
    if not metadata.get('compact_reports'):
        _extra(mrow.cells[2], f'Отобрано кандидатов: {len(rows)}', size=8.2, before=4)

    advisory = advisory or []
    click_advisory = sorted((x for x in advisory if x.get('kind') == 'click'),
                            key=lambda x: float(x.get('start', 0)))
    other_advisory = [x for x in advisory if x.get('kind') != 'click']
    rows = [x for x in rows if x.get('kind') not in ADVISORY_KINDS]
    primary = [x for x in rows if not _editorial_variant(x)]
    editorial = [x for x in rows if _editorial_variant(x)]
    if metadata.get('compact_reports'):
        # The narrator needs corrections, not a debugging dashboard full of
        # model disagreement counts (1,425 raw plosives / 95 pseudo-clicks).
        _p(d, f'По тексту: {len(primary)}   |   Звук и произношение: {len(advisory)}',
           size=9.1, color='navy', bold=True, before=6, after=5)
        if metadata.get('dual_mode') and metadata.get('not_rechecked'):
            _p(d, 'Часть расхождений не прошла независимую проверку. '
               'Это НЕ означает отсутствие ошибок.',
               size=8.3, color='amber_text', after=3)
    else:
        _p(d, f'Основные находки: {len(primary)}   |   Редакционные варианты: {len(editorial)}   |   Звук и произношение: {len(advisory)}',
           size=9.1, color='navy', bold=True, before=8, after=5)
        _p(d, f'Машинных гипотез в полном журнале: {metadata.get("total", len(rows))}. '
           'Это НЕ число ошибок диктора. Подтверждённые слушателем замечания отмечаются отдельно.',
           size=8.4, color='muted', after=3)
        if metadata.get('dual_mode'):
            _p(d, f'Независимая сверка: {metadata.get("dual_checked",0)} из '
                   f'{metadata.get("dual_eligible",0)} подходящих кандидатов. '
                   f'Режим: {metadata.get("verification_mode","fast")}.',
                   size=8.5, color='muted', after=3)
        if metadata.get('dual_mode') and metadata.get('not_rechecked'):
            _p(d, f'Не проверялись второй речевой моделью: {metadata["not_rechecked"]}. '
               'Эти предварительные расхождения отложены по лимиту выбранного режима. '
               'Они НЕ являются установленными ошибками диктора.',
               size=8.3, color='amber_text', after=3)
        if metadata.get('dual_mode') and metadata.get('dual_unconfirmed'):
            _p(d, f'Проверены, но не получили независимого подтверждения: {metadata["dual_unconfirmed"]}. '
               'Результаты доступны для прослушивания в приложении.',
               size=8.3, color='amber_text', after=3)
    if metadata.get('alignment_failures'):
        _p(d, 'ВАЖНО: проверка неполная. В ' +
           str(metadata['alignment_failures']) +
           ' участке(ах) речь не распознана либо рукопись не удалось '
           'надёжно сопоставить с записью. Отсутствие других замечаний '
           'НЕ означает, что ошибок нет. Прослушайте указанные таймкоды.',
           size=9.0, color='amber_text', bold=True, before=5, after=6)

    acoustic_quality = metadata.get('click_quality', {})
    if acoustic_quality.get('unreliable'):
        if metadata.get('compact_reports'):
            _p(d, 'Поиск монтажных щелчков в этой части недостаточно надёжен. '
               'Обычные речевые импульсы исключены, но отдельные настоящие '
               'метки могли быть пропущены.',
               size=8.6, color='amber_text', bold=True, before=4, after=4)
        else:
            _p(d,
               'ВНИМАНИЕ: поиск щелчков в этой записи не прошёл контроль '
               'достоверности. Детектор отметил ' +
               str(acoustic_quality.get('raw', 0)) +
               ' коротких импульсов, в том числе обычные речевые звуки. '
               'Неподтверждённые массовые сигналы убраны из Word, '
               'но это НЕ означает отсутствие настоящих щелчков. '
               'Исходные гипотезы сохранены в проекте, однако '
               'автоматический поиск меток неполон. Ненадёжные сигналы '
               'не выдаются за ошибки диктора.',
               size=9.0, color='amber_text', bold=True, before=5, after=6)
    section_no = 1
    long_readings = []
    def add_reading(table, item, no):
        _append_reading(table, item, no)
        if any(len(re.sub(r'\s+', ' ', str(item.get(k) or '—')).strip()) > 220
               for k in ('expected', 'spoken')):
            long_readings.append(item)

    if metadata.get('compact_reports'):
        # Father follows time, not detector type. A click at 15:00 must not
        # appear before a major reading omission at 01:00, and source words
        # must remain distinguishable from unconfirmed sound hypotheses.
        combined: list[dict] = list(primary) + list(advisory)
        combined.extend(dict(item, _needs_listening=True)
                        for item in (needs_listening or []))
        unique: dict[str, dict] = {}
        for item in combined:
            identity = str(item.get('id') or
                           f"{item.get('kind')}|{item.get('start')}|{item.get('expected')}")
            if identity not in unique:
                unique[identity] = item
        combined = sorted(unique.values(),
                          key=lambda item: (float(item.get('start', 0)),
                                            item.get('kind', '')))
        _section(d, 'МЕСТА ДЛЯ ПРОВЕРКИ ПО ВРЕМЕНИ', section_no)
        if combined:
            table = _new_table(
                d, ('№ / ВРЕМЯ', 'ПО РУКОПИСИ / ОЖИДАЕТСЯ',
                    'РАСПОЗНАНО / ЗВУК', 'ТИП / ЧТО ПРОВЕРИТЬ'),
                (2.2, 4.4, 4.4, 6.3))
            for no, item in enumerate(combined, 1):
                _append_compact_finding(table, item, no)
                if (item.get('kind') not in ADVISORY_KINDS and
                    any(len(re.sub(r'\s+', ' ', str(item.get(k) or '—')).strip()) > 220
                        for k in ('expected', 'spoken'))):
                    long_readings.append(item)
        else:
            _p(d, 'Существенных кандидатов не выявлено. '
               'Это не доказывает отсутствие ошибок в записи.',
               size=9.3, color='muted', before=3, after=4)
    else:
        # Mouth clicks and edit pops are a primary narrator task: put them first.
        if click_advisory:
            _section(d, 'ЗВУК: ВОЗМОЖНЫЕ ЩЕЛЧКИ — ПРОСЛУШАТЬ', section_no)
            _p(d, 'Кандидаты получены из звукового сигнала, не из распознавания слов. '
               'Они не доказывают дефект, но отмечены для проверки в наушниках.',
               size=8.5, color='amber_text', after=5)
            click_table = _new_table(d,
                ('№ / ТОЧНОЕ ВРЕМЯ', 'ВОЗМОЖНЫЙ ДЕФЕКТ', 'ОБЪЯСНЕНИЕ / ДЕЙСТВИЕ'),
                (2.2, 4.5, 10.6))
            for i, item in enumerate(click_advisory, 1):
                _append_advisory(click_table, item, i)
            section_no += 1
        _section(d, 'Кандидаты: замены, пропуски и повторы', section_no)
        if primary:
            table = _new_table(d,
                ('№ / ВРЕМЯ', 'ПО РУКОПИСИ', 'РАСПОЗНАНО', 'ТИП / ЧТО СДЕЛАТЬ'),
                (2.2, 4.4, 4.4, 6.3))
            for i, item in enumerate(primary, 1):
                add_reading(table, item, i)
        else:
            _p(d, 'По выбранным критериям серьёзных кандидатов нет. Это НЕ гарантирует отсутствия ошибок.',
               size=9.4, color='muted', before=3, after=4)

        needs_listening = needs_listening or []
        if needs_listening:
            section_no += 1
            _section(d, 'ВАЖНО: неподтверждённые участки для прослушивания', section_no)
            _p(d, 'Это не установленные ошибки. Программа не получила независимого доказательства; '
               'границы записи особенно важно сверить вручную.',
               size=8.4, color='amber_text', after=4)
            table = _new_table(d,
                ('№ / ВРЕМЯ', 'ПО РУКОПИСИ', 'РАСПОЗНАНО', 'ПРИЧИНА ПРОВЕРКИ'),
                (2.2, 4.4, 4.4, 6.3))
            # Boundary warnings must not be hidden by the 10-item budget for
            # routine unverified candidates; these indicate possible blind spots.
            boundary_rows = [item for item in needs_listening if item.get('boundary_candidate')]
            other_rows = [item for item in needs_listening if not item.get('boundary_candidate')]
            # Rank unverified candidates by real listening value; sort selected
            # entries by time so the narrator can check them efficiently.
            ranked = sorted(other_rows, key=lambda x: (-_listening_priority(x), float(x.get('start', 0))))
            high_value = ranked if all_review_details else ranked[:10]
            shown = sorted(boundary_rows + high_value, key=lambda x: float(x.get('start', 0)))
            for i, item in enumerate(shown, 1):
                add_reading(table, item, i)
            if not all_review_details and len(other_rows)>10:
                _p(d, f'Ещё {len(other_rows)-10} кандидатов — в интерфейсе «Показывать сомнительные» и в дополнительном Word-журнале.',
                   size=8.2, color='muted', before=3)

        if editorial:
            section_no += 1
            _section(d, 'Небольшие редакционные отличия', section_no)
            _p(d, 'Разные формы слов могут звучать естественно; проверяйте только при требовании дословности.',
               size=8.5, color='muted', after=5)
            table = _new_table(d,
                ('№ / ВРЕМЯ', 'ПО РУКОПИСИ', 'РАСПОЗНАНО', 'ТИП / ЧТО СДЕЛАТЬ'),
                (2.2, 4.4, 4.4, 6.3))
            for i, item in enumerate(editorial, 1):
                add_reading(table, item, i)

        if other_advisory:
            advisory = other_advisory
            if len(advisory) <= 2:
                # A single speculative click must not create a nearly empty page.
                _p(d, 'ЗВУК, УДАРЕНИЯ И ИНТОНАЦИЯ — ТОЛЬКО ДЛЯ ПРОСЛУШИВАНИЯ (кратко):',
                   size=8.0, color='muted', before=5, after=1)
                _p(d, 'Эти предположения не являются установленным браком.',
                   size=8.0, color='muted', after=2)
                mini = _new_table(d,
                    ('№ / ВРЕМЯ','ВОЗМОЖНОЕ СОБЫТИЕ','ОБЪЯСНЕНИЕ / ДЕЙСТВИЕ'),
                    (2.2, 4.5, 10.6))
                for i, item in enumerate(advisory, 1):
                    _append_advisory(mini, item, i)
            else:
                section_no += 1
                _section(d, 'ЗВУК, УДАРЕНИЯ И ИНТОНАЦИЯ — ТОЛЬКО ДЛЯ ПРОСЛУШИВАНИЯ', section_no)
                _p(d, 'События ниже не являются установленным браком: это предположения алгоритмов.',
                   size=8.6, color='amber_text', after=6)
                table = _new_table(d,
                    ('№ / ВРЕМЯ', 'ВОЗМОЖНОЕ СОБЫТИЕ', 'ОБЪЯСНЕНИЕ / ДЕЙСТВИЕ'),
                    (2.2, 4.5, 10.6))
                for i, item in enumerate(advisory if all_review_details else advisory[:35], 1):
                    _append_advisory(table, item, i)
                if not all_review_details and len(advisory) > 35:
                    _p(d, f'Остальные {len(advisory)-35} предположений доступны в дополнительном Word-журнале.',
                       size=8.5, color='muted', before=4)
    if long_readings:
        section_no += 1
        _section(d, 'Полный текст длинных фрагментов', section_no)
        _p(d, 'В таблице показано начало длинного фрагмента. Ниже — полная '
           'формулировка для переозвучки. Это не заменяет проверку по аудио.',
           size=8.5, color='muted', after=5)
        for item in long_readings:
            _p(d, fmt_time(item.get('start', 0)) + '  ·  ' +
               CATEGORIES.get(item.get('kind'), 'Расхождение'),
               size=9.0, color='navy', bold=True, before=6, after=2)
            for label, key in (('ПО РУКОПИСИ', 'expected'),
                               ('РАСПОЗНАНО', 'spoken')):
                full = re.sub(r'\s+', ' ', str(item.get(key) or '—')).strip()
                _p(d, label + ': ' + full, size=9.2, after=3)
    if metadata.get('uncertain'):
        _p(d, f'Не удалось надёжно сопоставить с рукописью: {metadata["uncertain"]} участков. '
           'Это слепые зоны автоматической проверки.',
           size=8.4, color='amber_text', before=9)
    _p(d, 'Порядок работы: откройте таймкод в приложении → прослушайте контекст → '
       'отметьте «Исправить» или «Не ошибка».', size=8.2, color='muted', before=12)
    foot = sec.footer.paragraphs[0]
    foot.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _font(foot.add_run('Audiobook QC  ·  '+datetime.now().strftime('%d.%m.%Y')+'  ·  Стр. '),
          7.6, color='muted')
    field = OxmlElement('w:fldSimple')
    field.set(qn('w:instr'), 'PAGE')
    foot._p.append(field)
    return d


def _listening_priority(item: dict) -> int:
    """Prefer meaningful unchecked passages, protecting contextual negation."""
    kind = item.get('kind')
    expected, spoken = item.get('expected', ''), item.get('spoken', '')
    if item.get('long_discrepancy'):
        # Structural 45+ word gaps are worth listening to even when the ASR
        # can only label them as uncertain alignment. NEVER call them proven.
        return 410 + min(30, int(item.get('disputed_word_count', 0)))
    if kind == 'omission':
        return 420 + min(30, len(tokenize(expected)))
    if kind == 'repeat':
        return 410
    if kind == 'replacement':
        if low_value_difference(spoken, expected):
            return -100
        # A true change of verbal action/person can LOOK like a mere
        # inflection. Preserve it for listening before downgrading endings.
        context_words = tokenize(str(item.get('before_anchor', '')) + ' ' +
                                 str(item.get('after_anchor', '')))
        if len(context_words) >= 2 and high_impact_word_contrast(spoken, expected):
            return 395
        if close_inflection_candidate(spoken, expected):
            return 5
        if chapter_heading_candidate(spoken, expected):
            return 0
        words = {normalize(w) for w in tokenize(spoken + ' ' + expected)}
        if words & {'не', 'ни', 'нет', 'без'}:
            return 390
        return 200 + min(30, len(tokenize(expected)))
    if kind == 'extra':
        return 120 + min(30, len(tokenize(spoken)))
    return 40


def generate_report(path: Path, project: dict, issues: list[dict], start: float, end: float,
                    final: bool = False, reviews: dict | None = None,
                    scope: str = 'full'):
    """Build the edit queue (essential) or the separate evidence log (full).

    A concise correction sheet must not mix in speculative acoustic events,
    minor word inflections or the entire backlog of ASR disagreements.
    Original evidence is retained in project JSON and the full review file.
    """
    if scope not in ('essential', 'full'):
        raise ValueError('Unknown Word report scope')
    reviews = reviews or {}
    rows = []
    for item in sorted(issues, key=lambda x: x['start']):
        # A listener has explicitly rejected this candidate. Keep the raw
        # JSON evidence, but do not put it back in a corrections document.
        if reviews.get(item.get('id')) == 'false':
            continue
        if item.get('kind') in ADVISORY_KINDS or effective_severity(item) != 'high':
            continue
        if (project.get('report_policy') in ('second-pass', 'dual-gigaam')
                and item.get('kind') in READING_KINDS and not item.get('rechecked')):
            continue
        if (project.get('report_policy') == 'dual-gigaam'
                and item.get('kind') in READING_KINDS and not item.get('dual_confirmed')):
            continue
        row = item.copy()
        row['review'] = reviews.get(item['id'], 'todo')
        rows.append(row)

    # A two-model-confirmed reading finding is already in the primary
    # correction list. Never repeat it under "unconfirmed" just because a
    # morphological ending also resembles an ASR uncertainty.
    primary_ids = {row.get('id') for row in rows}
    needs_listening = []
    for item in sorted(issues, key=lambda x: float(x.get('start', 0))):
        if (item.get('id') in primary_ids
                or reviews.get(item.get('id')) == 'false'
                or item.get('project_variant_allowed')):
            continue
        if (item.get('boundary_candidate') or item.get('alignment_failure')
            or item.get('long_discrepancy') or high_impact_unconfirmed(item) or
            (item.get('kind') == 'replacement' and
             close_inflection_candidate(item.get('spoken',''), item.get('expected','')) and
             item.get('dual_checked')) or
            (item.get('verification_skip') in ('budget', 'error') and
             item.get('kind') in READING_KINDS and
             not (item.get('kind') == 'replacement' and
                  low_value_difference(item.get('spoken',''), item.get('expected',''))))):
            entry = item.copy()
            entry['review'] = reviews.get(item.get('id'), 'todo')
            needs_listening.append(entry)

    advisory = []
    for item in sorted(issues, key=lambda x: x['start']):
        if item.get('kind') in ADVISORY_KINDS and reviews.get(item.get('id')) != 'false':
            row = item.copy()
            row['review'] = reviews.get(item.get('id'), 'todo')
            advisory.append(row)

    if scope == 'full':
        # This is explicitly called the FULL journal. Never silently omit
        # potentially meaningful candidates just because ten stronger items
        # appeared earlier. The short essential report keeps its strict cap.
        # Full is an evidence log, NOT a list of proven narrator errors.
        included_ids = {row.get('id') for row in rows}
        pending_ids = {row.get('id') for row in needs_listening}
        for item in sorted(issues, key=lambda x: float(x.get('start', 0))):
            if (reviews.get(item.get('id')) == 'false'
                    or item.get('project_variant_allowed')
                    or item.get('id') in included_ids
                    or item.get('id') in pending_ids):
                continue
            # Pure spelling/formatting equivalence (hyphenation, punctuation,
            # ё/е) is not something the narrator can fix by rerecording.
            # Preserve it in the source JSON, not in either Word document.
            if (item.get('kind') == 'replacement' and
                    low_value_difference(item.get('spoken', ''),
                                         item.get('expected', ''))):
                continue
            if (item.get('kind') in READING_KINDS or item.get('kind') == 'uncertain'):
                entry = item.copy()
                entry['review'] = reviews.get(item.get('id'), 'todo')
                needs_listening.append(entry)
                pending_ids.add(item.get('id'))

    # Never export every first-derivative spike as a mouth click: real
    # narration caused 3,103 triggers in 20 minutes in the father's report,
    # generating 346 pages. Share the SAME evidence/density gate with the GUI.
    selected_clicks, click_quality = select_editorial_clicks(
        issues, reviews, start=start, end=end)
    visible_ids = {item.get('id') for item in selected_clicks}
    # Only the MAIN correction sheet rejects speculative YAMNet noise.
    # An explicitly requested full evidence journal keeps its legacy
    # diagnostic detail without masquerading as narrator mistakes.
    sound_ids = {item.get('id') for item in select_actionable_sounds(
        advisory, reviews, start=start, end=end)}
    advisory = [item for item in advisory
                if (item.get('kind') == 'click' and item.get('id') in visible_ids)
                or (item.get('kind') in ('sound_event','clipping','hum','hiss','level_jump')
                    and (scope == 'full' or item.get('id') in sound_ids))
                or item.get('kind') not in (
                    'click','sound_event','clipping','hum','hiss','level_jump')]

    if scope == 'essential':
        # Include only a tiny, clearly UNCONFIRMED lexical-stress queue in
        # father's short Word. Generic ambiguous words without acoustic
        # evidence and incidental background noises stay in the FULL journal.
        # This is NOT a machine-certified list of wrong spoken accents.
        stress_candidates = [
            item for item in advisory
            if item.get('kind') == 'stress'
            and item.get('stress_signal') in (
                'meaningful_yo_contrast', 'acoustic_energy_mismatch')
        ]
        stress_candidates.sort(key=lambda item: (
            0 if item.get('stress_signal') == 'meaningful_yo_contrast' else 1,
            float(item.get('start', 0))))
        # Mouth clicks remain important, but ONLY candidates passing
        # the common acoustic-quality gate can enter the short correction
        # report. Raw low-confidence spikes stay in project data.
        clicks = [item for item in advisory
                  if item.get('kind') == 'click']
        sounds = [item for item in advisory
                  if item.get('kind') in ('sound_event','clipping','hum','hiss','level_jump')]
        advisory = clicks + sounds + stress_candidates[:6 if final else 3]
        # The default file is the narrator's *action list*, not a dump of
        # recognition guesses. Dangerous omissions, negations, and boundary
        # warnings remain visible even without independent confirmation.
        rows = [item for item in rows if not _editorial_variant(item)]
        boundaries = [item for item in needs_listening if item.get('boundary_candidate')]
        # A part with no recognized speech or unreliable manuscript alignment
        # MUST be visible in the father's concise Word. It is not a proven
        # misreading; it is a serious blind spot in the verification.
        unaligned = [item for item in needs_listening if
                     item.get('alignment_failure') and not item.get('boundary_candidate')]
        critical = [item for item in needs_listening
                    if not item.get('boundary_candidate') and not item.get('alignment_failure')
                    and _listening_priority(item) >= 390]
        critical.sort(key=lambda x: (-_listening_priority(x), float(x.get('start', 0))))
        needs_listening = boundaries + unaligned + critical[:8]
        # Sound and transcript have independent review paths: clicks are
        # included here regardless of the Whisper/GigaAM verdict.
    path.parent.mkdir(parents=True, exist_ok=True)
    label = 'Вся запись' if final else f'Часть · {fmt_time(start)}–{fmt_time(end)}'
    heading = ('ВАЖНЫЕ МЕСТА ДЛЯ ПРОСЛУШИВАНИЯ' if scope == 'essential'
               else 'Подробный журнал проверки озвучки')
    doc = _build_doc(heading, label, rows, {
        'audio_name': project['audio_name'], 'text_name': project['text_name'],
        'range': f'{fmt_time(start)}–{fmt_time(end)}',
        'total': len(issues),
        'dual_mode': project.get('report_policy') == 'dual-gigaam',
        'compact_reports': bool(project.get('compact_reports')) and scope == 'essential',
        'verification_mode': project.get('verification_mode', 'fast'),
        'dual_eligible': sum(bool(i.get('verification_eligible',i.get('kind') in READING_KINDS)) for i in issues),
        'dual_checked': sum(bool(i.get('dual_checked')) for i in issues),
        'not_rechecked': sum(bool(i.get('verification_eligible',i.get('kind') in READING_KINDS) and not i.get('dual_checked')) for i in issues),
        'dual_unconfirmed': sum(bool(i.get('kind') in READING_KINDS and i.get('dual_checked')
                                      and not i.get('dual_confirmed')) for i in issues),
        'uncertain': sum(i.get('kind') == 'uncertain' for i in issues),
        'alignment_failures': sum(bool(i.get('alignment_failure')) for i in issues),
        'click_quality': click_quality,
    }, advisory=advisory, needs_listening=needs_listening,
        all_review_details=(scope == 'full'))
    # Review clicks can regenerate an already-finished part while the next
    # part is being processed. A shared ".pending.docx" name caused competing
    # writers to overwrite/remove one another's temporary file on Mac/Win.
    # Each export gets its own temp name; only the COMPLETE DOCX is atomically
    # installed at the user-visible report path.
    tmp = path.with_name(path.stem + '.' + uuid.uuid4().hex + '.pending.docx')
    try:
        doc.save(str(tmp))
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
