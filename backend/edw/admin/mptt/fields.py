"""
Form components for working with trees.
"""
import hashlib
import logging

from django import forms
from django.core.cache import cache

from django.utils.encoding import smart_str

from django.utils.html import conditional_escape
from django.utils.safestring import mark_safe
from django.db.utils import ProgrammingError

from edw.models.mptt_info import TermInfo


__all__ = ('FullPathTreeNodeChoiceField',)

logger = logging.getLogger(__name__)


class FullPathTreeNodeChoiceFieldMixin:

    CHOICES_CACHE_TIMEOUT = 60

    def __init__(self, queryset, *args, **kwargs):

        self.joiner = kwargs.pop('joiner', ' / ')
        self.to_field_name = kwargs.pop('to_field_name', None)

        # if a queryset is supplied, enforce ordering
        if hasattr(queryset.model, '_mptt_meta'):
            mptt_opts = queryset.model._mptt_meta
            queryset = queryset.order_by(mptt_opts.tree_id_attr, mptt_opts.left_attr)

        super().__init__(queryset, *args, **kwargs)  # type: ignore[call-arg]  # ty: ignore[too-many-positional-arguments]

    def _get_choices(self):
        # If self._choices is set, then somebody must have manually set
        # the property self.choices. In this case, just return self._choices.
        hash = hashlib.md5(usedforsecurity=False)

        try:
            ids = list(self.queryset.values_list('id', flat=True))
        except ProgrammingError as exc:
            # Term table may not exist yet before initial migrations apply.
            logger.debug("Skipping FullPathTreeNodeChoiceField choices before migrations: %s", exc)
            return []

        hash_ids = ';'.join(str(x) for x in ids)
        hash_ids = hash_ids.encode('utf-8')
        hash.update(hash_ids)

        required = self.empty_label is not None and self.initial is not None

        key = "flPthTrNdChFld:{hash}:{required}".format(hash=hash.hexdigest(), required=required)

        if hasattr(self.queryset, '_queryset_hash') and self.queryset._queryset_hash == key:
            return self.queryset._choices_cache

        choices = cache.get(key, None)
        if choices is None:
            tree = TermInfo.decompress(self.queryset.model(), ids)

            choices = [] if required else [("", self.empty_label)]
            for id in ids:
                term = tree[id].term
                path = [term]
                parent_id = term.parent_id
                while parent_id is not None:
                    term = tree[parent_id].term
                    path.insert(0, term)
                    parent_id = term.parent_id
                choices.append((id, mark_safe(self.joiner.join([conditional_escape(smart_str(i)) for i in path]))))

            self.queryset._queryset_hash = key
            self.queryset._choices_cache = choices
            cache.set(key, choices, self.CHOICES_CACHE_TIMEOUT)

        return choices

    def _set_choices(self, value):
        # Современный Django убрал ChoiceField._set_choices: choices объявлены
        # property, а присваивание нормализует и значение виджета.
        self._choices = value
        self.widget.choices = value

    choices = property(_get_choices, _set_choices)


class FullPathTreeNodeChoiceField(FullPathTreeNodeChoiceFieldMixin, forms.ModelChoiceField):
    """
    A ModelChoiceField for tree nodes.
    """
