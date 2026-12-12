# -*- coding: utf-8 -*-
"""
Pluggable full-text & typo-tolerant search package for ``django-edw``.
"""
from __future__ import unicode_literals

from edw.search.backends import (
    BaseSearchBackend,
    DefaultSearchBackend,
    PostgresSearchBackend,
    SqliteFallbackSearchBackend,
    get_search_backend,
)
from edw.search.filters import EDWEntitySearchFilter, EDWTermSearchFilter
from edw.search.normalize import (
    build_prefix_tsquery,
    extract_interior_trigrams,
    extract_trigrams,
    fold_search_text,
    light_stem,
    split_tsquery_words,
    tokenize_search_query,
    trigram_similarity,
    trigram_word_similarity,
)

__all__ = [
    'BaseSearchBackend',
    'DefaultSearchBackend',
    'PostgresSearchBackend',
    'SqliteFallbackSearchBackend',
    'get_search_backend',
    'EDWTermSearchFilter',
    'EDWEntitySearchFilter',
    'fold_search_text',
    'tokenize_search_query',
    'split_tsquery_words',
    'build_prefix_tsquery',
    'light_stem',
    'extract_trigrams',
    'extract_interior_trigrams',
    'trigram_similarity',
    'trigram_word_similarity',
]
