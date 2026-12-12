# -*- coding: utf-8 -*-
"""
Text normalization, safe PostgreSQL ``tsquery`` construction, lightweight
morphological stem folding, and character 3-gram similarity utilities for
``django-edw`` full-text and typo-tolerant search.

Zero external dependencies; compatible with PostgreSQL 16 built-in ``pg_catalog``
FTS and SQLite fallback execution.
"""
from __future__ import unicode_literals

import re
import unicodedata


_WHITESPACE_RE = re.compile(r'\s+')
# Preserves clinical/catalog codes (e.g. HP:0001250, G40.9, st-phenotyped) as single tokens
_TOKEN_RE = re.compile(r'[0-9a-zа-я]+(?:[:.\-_][0-9a-zа-я]+)*')
# Strictly alphanumeric/Cyrillic/Latin words safe for raw PostgreSQL tsquery ``word:*``
_TS_WORD_RE = re.compile(r'[0-9a-zа-я]+')

_RU_SUFFIXES = (
    'иями', 'ями', 'ами', 'ого', 'его', 'ому', 'ему', 'ыми', 'ими',
    'ая', 'яя', 'ое', 'ее', 'ые', 'ие', 'ой', 'ей', 'ый', 'ий',
    'ую', 'юю', 'ам', 'ям', 'ах', 'ях', 'ом', 'ем', 'ым', 'им',
    'ия', 'ии', 'ию', 'ие', 'ья', 'ьи', 'ью',
    'ов', 'ев', 'ей', 'ам',
    'а', 'я', 'о', 'е', 'ы', 'и', 'у', 'ю',
)
_EN_SUFFIXES = ('ings', 'ing', 'ies', 'ied', 'ed', 'es', 's')

_STOPWORDS = frozenset({
    'и', 'в', 'во', 'на', 'с', 'со', 'по', 'из', 'за', 'от', 'до', 'при', 'для', 'или', 'не', 'без',
    'the', 'of', 'in', 'on', 'with', 'and', 'or', 'to', 'for', 'by', 'at', 'a', 'an',
})


def fold_search_text(text):
    """NFKC-normalize, lowercase, fold ``ё -> е``, and collapse whitespace."""
    if not text:
        return ''
    norm = unicodedata.normalize('NFKC', str(text)).lower().replace('ё', 'е')
    return _WHITESPACE_RE.sub(' ', norm).strip()


def tokenize_search_query(query, max_tokens=12):
    """Extract normalized tokens (preserving codes like ``hp:0001250``, ``g40.9``)."""
    folded = fold_search_text(query)
    if not folded:
        return []
    raw_tokens = _TOKEN_RE.findall(folded)
    if not raw_tokens:
        return []
    meaningful = [t for t in raw_tokens if t not in _STOPWORDS]
    chosen = meaningful if meaningful else raw_tokens
    seen = set()
    out = []
    for tok in chosen:
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
            if len(out) >= max_tokens:
                break
    return out


def split_tsquery_words(query, max_words=12):
    """Extract strictly operator-free words safe for PostgreSQL ``to_tsquery('word:*')``."""
    folded = fold_search_text(query)
    if not folded:
        return []
    words = [w for w in _TS_WORD_RE.findall(folded) if len(w) >= 2 and w not in _STOPWORDS]
    if not words:
        words = [w for w in _TS_WORD_RE.findall(folded) if w]
    seen = set()
    out = []
    for w in words:
        if w not in seen:
            seen.add(w)
            out.append(w)
            if len(out) >= max_words:
                break
    return out


def build_prefix_tsquery(query, operator='&', max_words=12):
    """Build an injection-safe PostgreSQL prefix ``tsquery`` string (e.g. ``'миопат:* & детск:*'``)."""
    op = ' | ' if operator == '|' else ' & '
    words = split_tsquery_words(query, max_words=max_words)
    if not words:
        return ''
    return op.join('{}:*'.format(w) for w in words)


def light_stem(word):
    """Deterministic lightweight RU/EN stemmer for SQLite fallback and prefix matching."""
    w = fold_search_text(word)
    if len(w) < 4:
        return w
    if any('а' <= ch <= 'я' for ch in w):
        # Strip adjective/noun endings while keeping at least 4 root characters
        for suf in ('ный', 'ний', 'ная', 'няя', 'ное', 'нее', 'ные', 'ние', 'ного', 'него', 'ному', 'нему'):
            if w.endswith(suf) and len(w) - len(suf) >= 4:
                w = w[:-len(suf)]
                break
        else:
            for suf in _RU_SUFFIXES:
                if w.endswith(suf) and len(w) - len(suf) >= 4:
                    w = w[:-len(suf)]
                    break
        # Common Slavic consonant alternation at stem boundary (e.g. судорож- / судорог-)
        if len(w) >= 5 and w[-1] in ('ж', 'ч', 'ш'):
            return w[:-1]
        return w
    for suf in _EN_SUFFIXES:
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            if suf in ('ies', 'ied'):
                return w[:-3] + 'y'
            return w[:-len(suf)]
    return w


def extract_trigrams(text, max_trigrams=128):
    """
    Extract ``pg_trgm``-compatible word-padded character 3-grams from ``text``.

    Each word ``w`` (length >= 2) is padded as ``'  ' + w + ' '`` so word prefixes
    carry extra weight, matching PostgreSQL ``pg_trgm`` semantics without requiring
    ``CREATE EXTENSION pg_trgm``.
    """
    folded = fold_search_text(text)
    if not folded:
        return []
    words = _TS_WORD_RE.findall(folded)
    grams = set()
    for word in words:
        if len(word) < 2:
            continue
        padded = '  {} '.format(word)
        for idx in range(len(padded) - 2):
            grams.add(padded[idx:idx + 3])
    return sorted(grams)[:max_trigrams]


def extract_interior_trigrams(text, max_trigrams=8):
    """Return distinctive space-free 3-grams suitable for ``ILIKE '%tri%'`` candidate prefiltering."""
    folded = fold_search_text(text)
    if not folded:
        return []
    words = sorted(
        (w for w in _TS_WORD_RE.findall(folded) if len(w) >= 3 and w not in _STOPWORDS),
        key=len,
        reverse=True,
    )
    out = []
    seen = set()
    for word in words:
        # Prefer prefix, middle, and suffix trigrams of each word so single-char typos
        # in the middle/start/end still leave untouched trigrams.
        indices = [0, max(0, (len(word) - 3) // 2), max(0, len(word) - 3)]
        for i in range(len(word) - 2):
            indices.append(i)
        for idx in indices:
            tri = word[idx:idx + 3]
            if len(tri) == 3 and tri not in seen:
                seen.add(tri)
                out.append(tri)
                if len(out) >= max_trigrams:
                    return out
    return out


def _dice_from_sets(set_a, set_b):
    if not set_a or not set_b:
        return 0.0
    inter = len(set_a & set_b)
    if not inter:
        return 0.0
    return (2.0 * inter) / float(len(set_a) + len(set_b))


def trigram_similarity(query, candidate):
    """Full-string Sørensen–Dice 3-gram similarity in ``[0.0, 1.0]``."""
    qa = set(extract_trigrams(query, max_trigrams=256))
    cb = set(extract_trigrams(candidate, max_trigrams=256))
    return _dice_from_sets(qa, cb)


def trigram_word_similarity(query, candidate):
    """
    Windowed word-level 3-gram similarity (analogous to PostgreSQL ``word_similarity``).

    Prevents long ontology labels/definitions from diluting the similarity score of
    a 1-2 word clinical query (e.g. ``'микроцефолия'`` vs ``'Врожденная микроцефалия'``).
    """
    q_words = _TS_WORD_RE.findall(fold_search_text(query))
    c_words = _TS_WORD_RE.findall(fold_search_text(candidate))
    if not q_words or not c_words:
        return 0.0

    q_set = set(extract_trigrams(' '.join(q_words), max_trigrams=256))
    if not q_set:
        return 0.0

    full_score = _dice_from_sets(q_set, set(extract_trigrams(' '.join(c_words), max_trigrams=256)))
    win = min(len(q_words), len(c_words))
    best = full_score
    for size in {win, min(len(c_words), win + 1)}:
        if size <= 0:
            continue
        for start in range(0, len(c_words) - size + 1):
            sub_set = set(extract_trigrams(' '.join(c_words[start:start + size]), max_trigrams=256))
            score = _dice_from_sets(q_set, sub_set)
            if score > best:
                best = score
    return best
