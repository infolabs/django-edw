# -*- coding: utf-8 -*-
"""
DRF filter backends connecting ``TermViewSet`` and ``EntityViewSet`` to
``edw.search.backends.get_search_backend()``.
"""
from __future__ import unicode_literals

from rest_framework.filters import BaseFilterBackend, SearchFilter

from edw.search.backends import get_search_backend


WRITE_ACTIONS = frozenset({
    'create', 'update', 'partial_update', 'destroy',
    'bulk_update', 'partial_bulk_update', 'bulk_destroy',
})


def extract_request_search_query(request, primary_param='search', alias_param='q'):
    params = getattr(request, 'query_params', None) or getattr(request, 'GET', {})
    raw = params.get(primary_param)
    if (raw is None or str(raw).strip() == '') and alias_param:
        raw = params.get(alias_param)
    return '' if raw is None else str(raw).strip()


class EDWTermSearchFilter(SearchFilter):
    """
    Full-text and typo-tolerant term search backend for ``TermViewSet``.

    Accepts ``?search=<query>`` (or ``?q=<query>``), skips write/delete actions
    to preserve E9/R1 bulk-delete scope invariants, and ranks results by relevance
    whenever no explicit ``?ordering=`` parameter is supplied.
    """

    def filter_queryset(self, request, queryset, view):
        action = getattr(view, 'action', None)
        if action in WRITE_ACTIONS:
            return queryset
        query = extract_request_search_query(request, primary_param=self.search_param, alias_param='q')
        if not query:
            return queryset
        params = getattr(request, 'query_params', None) or getattr(request, 'GET', {})
        apply_ranking = not bool(params.get('ordering'))
        return get_search_backend().search_terms(
            queryset, query, request=request, view=view, apply_ranking=apply_ranking,
        )


class EDWEntitySearchFilter(BaseFilterBackend):
    """
    Full-text entity search backend for ``EntityViewSet`` (``list``, ``pivot``,
    ``facet_counts``).

    Delegates first to ``model_class._rest_meta.filter_search`` / ``filter_queryset``
    when a consuming domain (such as GoGen MDM) defines custom role-aware / Zero-PII
    search policies, and falls back to ``get_search_backend().search_entities`` using
    ``getattr(view, 'search_fields', None)`` or ``_rest_meta.search_fields``.
    """

    search_param = 'search'
    alias_param = 'q'

    def filter_queryset(self, request, queryset, view):
        action = getattr(view, 'action', None)
        if action in WRITE_ACTIONS:
            return queryset

        query = extract_request_search_query(
            request, primary_param=self.search_param, alias_param=self.alias_param,
        )
        if not query:
            return queryset

        # Avoid double execution if DynamicFilterMixin or EntityFilter already ran domain search.
        if getattr(request, '_edw_entity_search_applied', False):
            return queryset

        model_class = getattr(view, 'model_class', None) or queryset.model
        rest_meta = getattr(model_class, '_rest_meta', None)
        domain_filter = getattr(rest_meta, 'filter_search', None) if rest_meta is not None else None

        def _apply_to_qs(target_qs):
            if callable(domain_filter):
                # RESTMeta.filter_search can be an unbound function expecting (filter_or_self, name, qs, value)
                # or a callable accepting (request, qs, value). Support the DynamicFilterSet convention cleanly:
                stub = type(str('_SearchFilterStub'), (object,), {'request': request, 'view': view})()
                return domain_filter(stub, self.search_param, target_qs, query)
            search_fields = getattr(view, 'search_fields', None)
            if not search_fields and rest_meta is not None:
                search_fields = getattr(rest_meta, 'search_fields', None)
            return get_search_backend().search_entities(
                target_qs, query, request=request, view=view, search_fields=search_fields,
            )

        filtered = _apply_to_qs(queryset)
        setattr(request, '_edw_entity_search_applied', True)

        # Keep DataMart disjunctive facet baseline (_initial_queryset) consistent with active text search.
        get_dict = getattr(request, 'GET', None)
        if isinstance(get_dict, dict) or hasattr(get_dict, '__getitem__'):
            try:
                init_qs = get_dict.get('_initial_queryset')
                if init_qs is not None:
                    get_dict['_initial_queryset'] = _apply_to_qs(init_qs)
            except Exception:
                pass
        return filtered
