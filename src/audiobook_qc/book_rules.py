"""Per-book, explicitly accepted reading variants. No model training or cloud use.

A rule is scoped to ONE project and exact normalized (expected, spoken) phrase.
All original findings remain in part JSON; the user can clear the rules.
"""
from __future__ import annotations

from .analysis import normalize, tokenize


def phrase_key(phrase: str) -> str:
    return ' '.join(normalize(w) for w in tokenize(phrase))


def pair_key(expected: str, spoken: str) -> str:
    return phrase_key(expected) + '\u0000' + phrase_key(spoken)


def apply_book_rules(issues: list[dict], rules: dict) -> list[dict]:
    accepted = {pair_key(x.get('expected',''), x.get('spoken',''))
                for x in rules.get('allowed', []) if isinstance(x, dict)}
    result = []
    for issue in issues:
        item = dict(issue)
        if item.get('kind') == 'replacement' and pair_key(item.get('expected',''), item.get('spoken','')) in accepted:
            item['project_variant_allowed'] = True
            item['book_rule'] = 'Допустимый вариант, подтверждённый слушателем для этой книги.'
        else:
            item.pop('project_variant_allowed', None)
            item.pop('book_rule', None)
        result.append(item)
    return result
