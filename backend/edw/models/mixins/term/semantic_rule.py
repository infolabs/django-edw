# -*- coding: utf-8 -*-
from __future__ import unicode_literals

from functools import reduce
from operator import or_

from django.db import models


# ==============================================================================
# Semantic expression
# ==============================================================================
class SemanticNode(object):
    """
    RUS: Узел логического выражения семантического фильтра.

    * ``kind == 'q'``   — условие на термины одной строки связи «объект–термин»
      (``Q`` по полю ``field_name``); компилируется в один подзапрос ``EXISTS``;
    * ``kind == 'not'`` — отрицание условия на термины (``NOT EXISTS``);
    * ``kind == 'and'`` / ``'or'`` — конъюнкция / дизъюнкция дочерних узлов.

    В отличие от ``make_filters`` выражение не раскрывается в КНФ: размер выражения
    линеен по числу выбранных терминов, а не экспоненциален (``OR`` над ``AND``).
    """
    __slots__ = ('kind', 'q', 'children')

    def __init__(self, kind, q=None, children=()):
        self.kind = kind
        self.q = q
        self.children = list(children)

    def __repr__(self):
        if self.kind == 'q':
            return 'Q{}'.format(self.q)
        if self.kind == 'not':
            return 'NOT(Q{})'.format(self.q)
        return '{}({})'.format(self.kind.upper(), ', '.join(repr(x) for x in self.children))

    @property
    def has_not(self):
        """RUS: Содержит ли поддерево узел отрицания ``'not'``."""
        if self.kind == 'not':
            return True
        return any(x.has_not for x in self.children)

    @property
    def exists_count(self):
        """RUS: Число подзапросов ``EXISTS`` / ``NOT EXISTS`` при компиляции выражения как есть."""
        if self.kind in ('q', 'not'):
            return 1
        return sum(x.exists_count for x in self.children)

    @property
    def cnf_size(self):
        """RUS: Число конъюнктов (подзапросов ``EXISTS``) после раскрытия в КНФ (как ``make_filters``)."""
        if self.kind in ('q', 'not'):
            return 1
        if self.kind == 'and':
            return sum(x.cnf_size for x in self.children)
        size = 1
        for x in self.children:
            size *= x.cnf_size
        return size

    def to_cnf(self):
        """RUS: Список ``Q`` в КНФ для положительных выражений (каждый элемент — один ``EXISTS``)."""
        if self.kind == 'not':
            raise ValueError("Cannot convert negated SemanticNode('not') to positive-only CNF clauses.")
        if self.kind == 'q':
            return [self.q]
        if self.kind == 'and':
            return [q for x in self.children for q in x.to_cnf()]
        result = [models.Q()]
        first = True
        for x in self.children:
            clauses = x.to_cnf()
            if first:
                result, first = clauses, False
            else:
                result = [a | b for a in result for b in clauses]
        return result


def semantic_q(q):
    return SemanticNode('q', q=q)


def semantic_not(q):
    return SemanticNode('not', q=q)


def semantic_or(nodes):
    """RUS: Дизъюнкция с упрощением: вложенные OR разворачиваются, все ``q`` сливаются в один ``EXISTS``."""
    flat = []
    for node in nodes:
        if node is None:
            continue
        flat.extend(node.children if node.kind == 'or' else [node])
    qs = [x.q for x in flat if x.kind == 'q']
    others = [x for x in flat if x.kind != 'q']
    merged = ([semantic_q(reduce(or_, qs))] if qs else []) + others
    if not merged:
        return None
    return merged[0] if len(merged) == 1 else SemanticNode('or', children=merged)


def semantic_and(nodes):
    """RUS: Конъюнкция с упрощением: вложенные AND разворачиваются, а все ``not`` сливаются по закону де Моргана в один ``NOT EXISTS``."""
    flat = []
    for node in nodes:
        if node is None:
            continue
        flat.extend(node.children if node.kind == 'and' else [node])
    not_qs = [x.q for x in flat if x.kind == 'not']
    others = [x for x in flat if x.kind != 'not']
    merged = others + ([semantic_not(reduce(or_, not_qs))] if not_qs else [])
    if not merged:
        return None
    return merged[0] if len(merged) == 1 else SemanticNode('and', children=merged)


# ==============================================================================
# SemanticRuleFilterMixin
# ==============================================================================
class SemanticRuleFilterMixin(object):
    """
    RUS: Миксин фильтр Семантическое правило.
    """

    def make_filters(self, *args, **kwargs):
        '''
        :return: queryset filters
        RUS: Возбуждает исключение, метод make_filters должен быть переопределен в дочерних классах.
        '''
        raise NotImplementedError(
            '{cls}.make_filters must be implemented.'.format(
                cls=self.__class__.__name__
            )
        )

    def make_expression(self, *args, **kwargs):
        '''
        :return: SemanticNode or None
        RUS: Логическое выражение фильтра без раскрытия в КНФ; переопределяется в дочерних классах.
        '''
        raise NotImplementedError(
            '{cls}.make_expression must be implemented.'.format(
                cls=self.__class__.__name__
            )
        )

    def make_leaf_filters(self, field_name):
        """
        RUS: Фильтр по термину-листу выбора: сам термин или любой его активный потомок.
        ID потомков берутся из атрибута, заполненного при сборке дерева
        (`BaseTerm._preload_active_descendants_ids`, один запрос на всё дерево); если его нет —
        отдельный запрос. Список `term_id IN (...)` позволяет PostgreSQL использовать индекс
        по `term_id`: на 1 млн объектов это в разы быстрее условия по диапазону MPTT через JOIN.
        """
        if self.active and self.pk is not None:
            if self.is_leaf_node() or bool(self.system_flags and self.system_flags.exact_match):
                return [models.Q(**{field_name: self.pk})]
            ids = getattr(self, '_active_descendants_ids', None)
            if ids is None:
                ids = list(self.get_descendants(include_self=True).active().values_list('id', flat=True))
            return [models.Q(**{field_name + '__in': ids})] if len(ids) > 1 else [models.Q(**{field_name: ids[0]})]
        else:
            return []

    def make_leaf_expression(self, field_name):
        filters = self.make_leaf_filters(field_name)
        return semantic_q(filters[0]) if filters else None


# ==============================================================================
# OrRuleFilterMixin
# ==============================================================================
class OrRuleFilterMixin(SemanticRuleFilterMixin):

    def make_filters(self, *args, **kwargs):
        term_info = kwargs.pop('term_info')
        field_name = kwargs.get('field_name')
        filters = list(filter(None, (x.term.make_filters(term_info=x, *args, **kwargs) for x in term_info)))
        if term_info.is_leaf or not filters:
            result = self.make_leaf_filters(field_name)
        else:
            result = filters[0]
            for z in filters[1:]:
                r = []
                for x in result:
                    for y in z:
                        r.append(x | y)
                result = r
            if self.pk is not None:
                result = [models.Q(**{field_name: self.pk}) | x for x in result]
        return result

    def make_expression(self, *args, **kwargs):
        term_info = kwargs.pop('term_info')
        field_name = kwargs.get('field_name')
        children = [node for node in (
            x.term.make_expression(term_info=x, *args, **kwargs) for x in term_info) if node is not None]
        if term_info.is_leaf or not children:
            return self.make_leaf_expression(field_name)
        if self.pk is not None:
            children.insert(0, semantic_q(models.Q(**{field_name: self.pk})))
        return semantic_or(children)


# ==============================================================================
# AndRuleFilterMixin
# ==============================================================================
class AndRuleFilterMixin(SemanticRuleFilterMixin):

    def make_filters(self, *args, **kwargs):
        term_info = kwargs.pop('term_info')
        field_name = kwargs.get('field_name')
        filters = list(filter(None, (
            x.term.make_filters(term_info=x, *args, **kwargs) for x in term_info if not x.is_leaf)))
        if term_info.is_leaf or not filters:
            result = self.make_leaf_filters(field_name)
        else:
            result = []
            for x in filters:
                for y in x:
                    result.append(y)
        return result

    def make_expression(self, *args, **kwargs):
        term_info = kwargs.pop('term_info')
        field_name = kwargs.get('field_name')
        children = [node for node in (
            x.term.make_expression(term_info=x, *args, **kwargs)
            for x in term_info if not x.is_leaf) if node is not None]
        if term_info.is_leaf or not children:
            return self.make_leaf_expression(field_name)
        return semantic_and(children)
