
import inspect
import uuid

from typing import (
    TYPE_CHECKING,
    Any,
    ClassVar,
    Union,
    Iterable,
    List,
    Set
)

from bitfield import BitField
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import models, IntegrityError, router, transaction
from django.db.models import Q, F
from django.utils.encoding import force_str
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from mptt.exceptions import InvalidMove
from mptt.managers import TreeManager
from mptt.models import MPTTModel, MPTTModelBase
from mptt.querysets import TreeQuerySet
from rest_framework.reverse import reverse

from .cache import add_cache_key, QuerySetCachedResultMixin
from .fields.tree import TreeForeignKey
from .mixins.rebuild_tree import RebuildTreeMixin
from .mixins.term.semantic_rule import (OrRuleFilterMixin, AndRuleFilterMixin, )
from .mptt_info import get_queryset_descendants, TermInfo
from .. import deferred
from .. import settings as edw_settings
from ..signals.mptt import MPTTModelSignalSenderMixin
from ..utils.circular_buffer_in_cache import RingBuffer
from ..utils.hash_helpers import get_unique_slug, hash_unsorted_list
from ..utils.set_helpers import uniq


# Process-local caches guarded by cross-worker cache generation tokens so
# repeated decompress / attribute-ancestor lookups avoid Redis pickle roundtrips
# (and BitField gettext_lazy proxy unpickling) while remaining coherent across
# workers and test `cache.clear()` calls.
DECOMPRESS_GEN_CACHE_KEY = 'edw:term_decompress:gen:v1'
ATTR_ANCESTORS_GEN_CACHE_KEY = 'edw:term_attr_anc:gen:v1'
_LOCAL_DECOMPRESS_TREES = {}
_LOCAL_ATTR_TOPOLOGY = {}


def _get_or_init_cache_gen_token(cache_key: str, timeout: int, local_store: dict) -> str:
    token = cache.get(cache_key)
    if not token:
        local_store.clear()
        token = uuid.uuid4().hex
        cache.set(cache_key, token, timeout)
    return str(token)


def _rotate_cache_gen_token(cache_key: str, timeout: int, local_store: dict) -> None:
    local_store.clear()
    try:
        cache.set(cache_key, uuid.uuid4().hex, timeout)
    except Exception:
        cache.delete(cache_key)


# ==============================================================================
# make_path
# ==============================================================================
def _join_path(joiner, field, ancestors):
    return joiner.join([force_str(getattr(i, field)) for i in ancestors])


def make_path(obj, items):
    """
    RUS: Создает путь.
    """
    obj.path = _join_path('/', 'slug', items)
    path_max_length = obj._meta.get_field('path').max_length
    if len(obj.path) > path_max_length:
        slug_max_length = obj._meta.get_field('slug').max_length
        short_path = obj.path[:path_max_length - slug_max_length - 1]
        obj.path = '/'.join([short_path.rstrip('/'), get_unique_slug(obj.slug, obj.id)])


# ==============================================================================
# TermUniqueError
# ==============================================================================
class TermUniqueError(IntegrityError):
    pass


# ==============================================================================
# BaseTermQuerySet
# ==============================================================================
class BaseTermQuerySet(QuerySetCachedResultMixin, TreeQuerySet):

    @add_cache_key('actv')
    def active(self):
        """
        RUS: Запрос к терминам.
        Возвращает только активные элементы.
        """
        return self.filter(active=True)

    def hard_delete(self):
        """
        RUS: Запрос на принудительное удаление терминов.
        """
        return super().delete()

    def delete(self):
        """
        RUS: Запрос на удаление терминов. за исключением объектов с запретом на удаление.
        """
        return super(BaseTermQuerySet, self.exclude(system_flags=self.model.system_flags.delete_restriction)).delete()

    @add_cache_key('slc1st')
    def slice_first(self):
        """
        RUS: Срез первого элемента
        """
        return self[:1]

    @add_cache_key('toplvl')
    def toplevel(self):
        """
        :return: all nodes which have no parent
        RUS: Возвращает все узлы дерева, у которых нет родителя, в результате применения фильтра.
        """
        return self.filter(parent__isnull=True)

    def leaf_only(self):
        """
        :return: all leaf nodes
        RUS: Возвращает все конечные узлы, в результате применения фильтра,
        где левый узел равен правому узлу, уменьшив значение поля на 1.
        """
        return self.filter(lft=F('rght')-1)

    def attribute_is_characteristic_or_mark(self):
        """
        RUS: Фильтр возвращает атрибуты с характеристиками или атрибуты с метками.
        """
        return self.filter(Q(attributes=self.model.attributes.is_characteristic) |
                           Q(attributes=self.model.attributes.is_mark))

    def _get_attribute_filter_cache_key(self, attribute_mode):
        """
        RUS: Возвращает ключь для кеширования по указаным атрибутам
        """
        return self.model.ATTRIBUTE_FILTER_CACHE_KEY_PATTERN.format(
            mode=int(attribute_mode)
        )

    @add_cache_key(_get_attribute_filter_cache_key)
    def attribute_filter(self, attribute_mode):
        """
        RUS: Возвращает термины содержащие указанный режим атрибута.
        """
        return self.filter(attributes=attribute_mode)

    def _get_attribute_exclude_cache_key(self, attribute_mode):
        """
        RUS: Возвращает ключь для кеширования по исключаемым атрибутам
        """
        return self.model.ATTRIBUTE_EXCLUDE_CACHE_KEY_PATTERN.format(
            mode=int(attribute_mode)
        )

    @add_cache_key(_get_attribute_exclude_cache_key)
    def attribute_exclude(self, attribute_mode):
        """
        RUS: Возвращает термины в которых отсутствует указанный режим атрибута.
        """
        return self.exclude(attributes=attribute_mode)

    def _get_select_related_cache_key(self, *fields):
        """
        RUS: Получает ключ для кэширования по связанным полям.
        """
        return self.model.SELECT_RELATED_CACHE_KEY_PATTERN.format(
            fields=':'.join(fields)
        )

    @add_cache_key(_get_select_related_cache_key)
    def select_related(self, *fields):
        """
        RUS: Возвращает связанные объекты запроса к терминам с применением кэша.
        """
        return super().select_related(*fields)

    def attribute_is_relation(self):
        """
        RUS: Возвращает связанные атрибуты с применением кэша.
        """
        return self.filter(attributes=self.model.attributes.is_relation)

    def no_external_tagging_restriction(self):
        """
        RUS: Возвращает атрибуты, у которых нет ограничения на внешние теги.
        """
        return self.exclude(system_flags=self.model.system_flags.external_tagging_restriction)


#==============================================================================
# BaseTermManager
#==============================================================================
class BaseTermManager(RebuildTreeMixin, TreeManager.from_queryset(BaseTermQuerySet)):
    """
    ENG: Customized model manager for our Term model.
    RUS: Адаптированная модель менеджера для модели Терминов.
    """
    pass


# ==============================================================================
# BaseTermMetaclass
# ==============================================================================
class BaseTermMetaclass(deferred.ForeignKeyBuilder, MPTTModelBase):
    """
    ENG: The BaseTerm class must refer to their materialized model definition, for instance when
    accessing its model manager.
    RUS: Метакласс базовых терминов
    """
    @classmethod
    def perform_model_checks(mcs, model_class):
        """
        ENG: Perform some safety checks on the TermModel being created.
        RUS: Выполняет некоторые проверки безопасности для создаваемой модели терминов TermModel.
        Создаваемый класс должен являться объектом ModelManager, наследуемой от BaseTermManager.
        """
        if not isinstance(model_class.objects, BaseTermManager):
            msg = "Class `{}.objects` must provide ModelManager inheriting from BaseTermManager"
            raise NotImplementedError(msg.format(model_class.__name__))


# ==============================================================================
# BaseTerm
# ==============================================================================
class BaseTerm(AndRuleFilterMixin, OrRuleFilterMixin, MPTTModelSignalSenderMixin, MPTTModel,
               metaclass=BaseTermMetaclass):
    """
    ENG: The fundamental parts of a enterprise data warehouse. In detail focused hierarchical dictionary of terms.
    RUS: Основные части корпоративного хранилища данных. Иерархический словарь терминов.
    """
    DECOMPRESS_BUFFER_CACHE_KEY = 'dc_bf'
    DECOMPRESS_BUFFER_CACHE_SIZE = edw_settings.CACHE_BUFFERS_SIZES['term_decompress']
    DECOMPRESS_CACHE_KEY_PATTERN = 't_i:{value_hash}:{fix_it}'
    EXCLUDED_TERMS_CACHE_KEY_PATTERN = 't_excl:{value_hash}'
    DECOMPRESS_CACHE_TIMEOUT = edw_settings.CACHE_DURATIONS['term_decompress']

    CHILDREN_BUFFER_CACHE_KEY = 't_ch_bf'
    CHILDREN_BUFFER_CACHE_SIZE = edw_settings.CACHE_BUFFERS_SIZES['term_children']
    CHILDREN_CACHE_KEY_PATTERN = '{parent_id}:chld'
    CHILDREN_CACHE_TIMEOUT = edw_settings.CACHE_DURATIONS['term_children']

    ANCESTORS_CACHE_KEY_PATTERN = '{id}:anc:{ascending:d}:{include_self:d}'
    ANCESTORS_CACHE_TIMEOUT = edw_settings.CACHE_DURATIONS['term_ancestors']

    ALL_ACTIVE_CHARACTERISTICS_DESCENDANTS_IDS_CACHE_KEY = 't_chr_ds_ids'
    ALL_ACTIVE_MARKS_DESCENDANTS_IDS_CACHE_KEY = 't_mrk_ds_ids'
    ALL_ATTRIBUTE_DESCENDANTS_IDS_CACHE_TIMEOUT = edw_settings.CACHE_DURATIONS['term_all_attribute_descendants_ids']

    ALL_ACTIVE_ROOT_IDS_CACHE_KEY = 't_a_r_ids'
    ALL_ACTIVE_ROOT_IDS_CACHE_TIMEOUT = edw_settings.CACHE_DURATIONS['term_all_active_root_ids']

    SELECT_RELATED_CACHE_KEY_PATTERN = '{fields}:sr'

    ATTRIBUTE_ANCESTORS_BUFFER_CACHE_KEY = 't_a_anc_bf'
    ATTRIBUTE_ANCESTORS_BUFFER_CACHE_SIZE = edw_settings.CACHE_BUFFERS_SIZES['term_attribute_ancestors']
    ATTRIBUTE_FILTER_CACHE_KEY_PATTERN = '{mode}:atf'
    ATTRIBUTE_EXCLUDE_CACHE_KEY_PATTERN = '{mode}:ate'
    ATTRIBUTE_ANCESTORS_CACHE_TIMEOUT = edw_settings.CACHE_DURATIONS['term_attribute_ancestors']

    IDS_BY_SLUG_CACHE_KEY_PATTERN = 't_sl_ids:{slug}'
    IDS_BY_SLUG_CACHE_TIMEOUT = edw_settings.CACHE_DURATIONS['term_ids_by_slug']

    OR_RULE = 10
    XOR_RULE = 20
    AND_RULE = 30
    SEMANTIC_RULES = (
        (OR_RULE, _('OR')),
        (XOR_RULE, _('XOR')),
        (AND_RULE, _('AND')),
    )
    ROOT_RULE = AND_RULE

    ATTRIBUTES = {
        0: ('is_characteristic', _('Is characteristic')),
        1: ('is_mark', _('Is mark')),
        2: ('is_relation', _('Is relation')),
    }

    STANDARD_SPECIFICATION = 10
    EXPANDED_SPECIFICATION = 20
    REDUCED_SPECIFICATION = 30
    SPECIFICATION_MODES = (
        (STANDARD_SPECIFICATION, _('Standard')),
        (EXPANDED_SPECIFICATION, _('Expanded')),
        (REDUCED_SPECIFICATION, _('Reduced')),
    )

    messages = {
        'delete_restriction': _('Delete restriction'),
        'change_parent_restriction': _('Change parent restriction'),
        'change_slug_restriction': _('Change slug restriction'),
        'change_semantic_rule_restriction': _('Change semantic rule restriction'),
        'has_child_restriction': _('Has child restriction'),
        'external_tagging_restriction': _('External tagging restriction'),
        'exact_match': _('Exact term match (do not include descendants)'),

        'parent_not_active': _('Parent node not active')
    }

    SYSTEM_FLAGS = {
        0: ('delete_restriction', messages['delete_restriction']),
        1: ('change_parent_restriction', messages['change_parent_restriction']),
        2: ('change_slug_restriction', messages['change_slug_restriction']),
        3: ('change_semantic_rule_restriction', messages['change_semantic_rule_restriction']),
        4: ('has_child_restriction', messages['has_child_restriction']),
        5: ('external_tagging_restriction', messages['external_tagging_restriction']),
        6: ('exact_match', messages['exact_match']),
    }

    parent = TreeForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, related_name='children',
                            db_index=True, verbose_name=_('Parent'))
    name = models.CharField(verbose_name=_('Name'), max_length=255, db_index=True)
    slug = models.SlugField(_("Term slug"), help_text=_("Used for URLs, auto-generated from name if blank."))
    path = models.CharField(verbose_name=_("Path"), max_length=255, db_index=True, editable=False, unique=True)
    semantic_rule = models.PositiveSmallIntegerField(verbose_name=_('Semantic Rule'),
                                                          choices=SEMANTIC_RULES, default=OR_RULE)
    attributes = BitField(flags=ATTRIBUTES, verbose_name=_('attributes'), null=True, default=None,
                          help_text=_("Specifying attributes of term."))
    specification_mode = models.PositiveSmallIntegerField(verbose_name=_('Specification Mode'),
                                                          choices=SPECIFICATION_MODES, default=STANDARD_SPECIFICATION)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created at"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("Updated at"))
    view_class = models.CharField(
        verbose_name=_('View Class'), max_length=255, null=True, blank=True,
        help_text=_('Space delimited class attribute, specifies one or more classnames for an entity.'))
    description = models.TextField(verbose_name=_('Description'), null=True, blank=True)
    active = models.BooleanField(default=True, verbose_name=_("Active"), db_index=True,
                                 help_text=_("Is this term active."))

    system_flags = BitField(flags=SYSTEM_FLAGS, verbose_name=_('system flags'), null=True, default=None)

    objects = BaseTermManager()

    # Whether the node type allows to have children.
    can_have_children = True

    if TYPE_CHECKING:
        _mptt_meta: ClassVar[Any]
        _tree_manager: ClassVar[Any]
        materialized: ClassVar[type["BaseTerm"]]
        attributes: Any
        system_flags: Any

    class Meta:
        """
        RUS: Метахарактеристики объекта.
        """
        abstract = True
        verbose_name = _("Term")
        verbose_name_plural = _("Topic model")

    class MPTTMeta:
        """
        RUS: Определяет порядок данных в дереве.
        """
        order_insertion_by = ['created_at']

    def __str__(self):
        return self.name

    def make_filters(self, *args, **kwargs):
        """
        RUS: Если семантическое правило «И», применяется миксин фильтра для семантического правила «И»,
        иначе применяется миксин фильтра для правила «ИЛИ».
        """
        if self.semantic_rule == self.AND_RULE:
            return AndRuleFilterMixin.make_filters(self, *args, **kwargs)
        else:
            return OrRuleFilterMixin.make_filters(self, *args, **kwargs)

    def make_expression(self, *args, **kwargs):
        """
        RUS: Логическое выражение семантического фильтра (без раскрытия в КНФ):
        правило «И» — конъюнкция, «ИЛИ»/«ИСКЛЮЧАЮЩЕЕ ИЛИ» — дизъюнкция.
        """
        if self.semantic_rule == self.AND_RULE:
            return AndRuleFilterMixin.make_expression(self, *args, **kwargs)
        else:
            return OrRuleFilterMixin.make_expression(self, *args, **kwargs)

    @cached_property
    def ancestors_list(self):
        """
        RUS: Возвращает список предков объекта.
        """
        return list(self.parent.get_ancestors(include_self=True)) if self.parent else []

    def clean(self, *args, **kwargs):
        """
        RUS: Проверка уникальности тега и ограничения в системных флагах.
        """
        model_class = self.__class__
        origin = None
        if bool(self.pk) and not inspect.isclass(self.pk) or self.pk == 0:
            try:
                origin = model_class.objects.get(pk=self.pk)
            except model_class.DoesNotExist:
                pass
        if self.system_flags:
            if origin is not None:
                if self.system_flags.change_slug_restriction and origin.slug != self.slug:
                    raise ValidationError(self.messages['change_slug_restriction'])
                if self.system_flags.change_parent_restriction and origin.parent_id != self.parent_id:
                    raise ValidationError(self.messages['change_parent_restriction'])
                if self.system_flags.change_semantic_rule_restriction and origin.semantic_rule != self.semantic_rule:
                    raise ValidationError(self.messages['change_semantic_rule_restriction'])
        if self.parent_id is not None and self.parent.system_flags.has_child_restriction:
            if origin is None or origin.parent_id != self.parent_id:
                raise ValidationError(self.messages['has_child_restriction'])
        return super().clean(*args, **kwargs)

    def _make_path(self, items):
        make_path(self, items)

    def save(self, *args, **kwargs):
        # determine whether this instance is already in the db
        """
        RUS: Определяет, создан ли объект в базе данных и сохраняет, если является уникальным,
        обновляя список id.
        """
        force_update = kwargs.get('force_update', False)
        do_correct_term_unique_error = kwargs.pop('do_correct_term_unique_error', True)
        # E9/R5: the whole save chain (validation reads, the atomic block and
        # the writes) uses one alias -- the write alias Django resolved for this
        # instance.  Opening an implicit ``default`` transaction here made the
        # InfLabs single-alias guard refuse the save halfway through.
        using = kwargs.get('using') or router.db_for_write(self.__class__, instance=self)
        kwargs['using'] = using
        if not force_update:
            model_class = self.__class__
            ancestors = self.ancestors_list
            try:
                origin = model_class._default_manager.using(using).get(pk=self.pk)
            except model_class.DoesNotExist:
                origin = None
            if not origin or origin.view_class != self.view_class:
                self.view_class = ' '.join([x.lower() for x in self.view_class.split()]) if self.view_class else None
            self._make_path(ancestors + [self, ])
            try:
                with transaction.atomic(using=using):
                    result = super().save(*args, **kwargs)
            except IntegrityError as e:
                if model_class._default_manager.using(using).exclude(pk=self.pk).filter(path=self.path).exists():
                    if do_correct_term_unique_error:
                        self.slug = get_unique_slug(self.slug, self.id)
                        self._make_path(ancestors + [self, ])
                        result = super().save(*args, **kwargs)
                    else:
                        raise TermUniqueError(e)
                else:
                    raise e
            if not origin or origin.active != self.active:
                if self.active:
                    update_id_list = list(self.get_family().values_list('id', flat=True))
                else:
                    update_id_list = list(self.get_descendants(include_self=False).values_list('id', flat=True))
                model_class._default_manager.using(using).filter(id__in=update_id_list).update(active=self.active)
        else:
            result = super().save(*args, **kwargs)
        return result

    def delete(self):
        """
        RUS: Удаляет объект, если нет системного флага с ограничением на удаление.
        """
        if not self.system_flags.delete_restriction:
            super().delete()

    def hard_delete(self):
        """
        RUS: Принудительно удаляет объект.
        """
        super().delete()

    def move_to(self, target, position='first-child'):
        """
        RUS: Перемещает термин, являющийся потомком, по дереву, если нет ограничений на перемещение.
        """
        if position in ('left', 'right'):
            if target.parent_id != self.parent_id:
                if self.system_flags.change_parent_restriction:
                    raise InvalidMove(self.messages['change_parent_restriction'])
                if target.parent_id is not None:
                    if target.parent.system_flags.has_child_restriction:
                        raise InvalidMove(self.messages['has_child_restriction'])
                    if self.active and not target.parent.active:
                        raise InvalidMove(self.messages['parent_not_active'])
        elif position in ('first-child', 'last-child'):
            if target.id != self.parent_id:
                if self.system_flags.change_parent_restriction:
                    raise InvalidMove(self.messages['change_parent_restriction'])
                if target.system_flags.has_child_restriction:
                    raise InvalidMove(self.messages['has_child_restriction'])
                if not target.active and self.active:
                    raise InvalidMove(self.messages['parent_not_active'])
        super().move_to(target, position)

    def get_children_cache_key(self):
        """
        RUS: Получает ключ кэша детей терминов.
        """
        return self.CHILDREN_CACHE_KEY_PATTERN.format(
            parent_id=self.id
        )

    @add_cache_key(get_children_cache_key)
    def get_children(self):
        """
        RUS: Применяет ключ кэша детей терминов.
        """
        return super().get_children()

    def get_ancestors_cache_key(self, ascending=False, include_self=False):
        """
        RUS: Получает ключ кэша предков терминов.
        """
        return self.ANCESTORS_CACHE_KEY_PATTERN.format(
            id=self.id,
            ascending=ascending,
            include_self=include_self
        )

    @add_cache_key(get_ancestors_cache_key)
    def get_ancestors(self, ascending=False, include_self=False):
        """
        RUS: Применяет ключ кэша предков терминов.
        """
        return super().get_ancestors(ascending, include_self)
    
    @staticmethod
    def decompress(value=None, fix_it=False):
        """
        Shortcut to TermInfo.decompress method
        RUS: Собирает дерево из класса TermInfo.
        """
        tree = TermInfo.decompress(TermModel(semantic_rule=TermModel.ROOT_RULE, active=True), value)

        if fix_it:
            invalid_ids = []
            for x in [x for x in tree.values() if not x.is_leaf]:
                if len(x) > 1 and (x.term.semantic_rule == BaseTerm.XOR_RULE):
                    invalid_ids.extend(x.get_descendants_ids())
                    x.is_leaf = True
                    del x[:]
            if invalid_ids:
                for pk in uniq(invalid_ids):
                    del tree[pk]

        BaseTerm._preload_active_descendants_ids(tree)
        return tree

    # Атрибут термина с ID его активных потомков (включая сам термин), заполняется при сборке дерева.
    ACTIVE_DESCENDANTS_IDS_ATTR = '_active_descendants_ids'

    @staticmethod
    def _preload_active_descendants_ids(tree):
        """
        RUS: Одним запросом загружает активных потомков всех нелистовых терминов, выбранных
        в дереве как листья, и кладёт их ID в атрибут термина. `make_leaf_filters` строит
        по ним `term_id IN (...)` (на 1 млн объектов это в разы быстрее условия по диапазону
        MPTT через JOIN с таблицей терминов) без отдельного запроса на каждый термин.
        Дерево из `cached_decompress` кэшируется вместе с этими ID и сбрасывается сигналами
        изменения терминов (`clear_decompress_buffer`).
        """
        terms = [x.term for x in tree.values() if x.is_leaf and x.term.pk is not None and x.term.active
                 and not x.term.is_leaf_node()
                 and not bool(x.term.system_flags and x.term.system_flags.exact_match)]
        if not terms:
            return
        opts = TermModel._mptt_meta
        rows = list(get_queryset_descendants(terms, include_self=True).active().order_by().values_list(
            'id', opts.tree_id_attr, opts.left_attr))
        for term in terms:
            tree_id = getattr(term, opts.tree_id_attr)
            lft, rght = getattr(term, opts.left_attr), getattr(term, opts.right_attr)
            setattr(term, BaseTerm.ACTIVE_DESCENDANTS_IDS_ATTR, sorted(
                pk for pk, row_tree_id, row_lft in rows if row_tree_id == tree_id and lft <= row_lft <= rght))

    @staticmethod
    def get_decompress_buffer():
        """
        RUS: Собирает кольцевой буфер с ключом кэша и указанием максимального размера.
        """
        return RingBuffer.factory(BaseTerm.DECOMPRESS_BUFFER_CACHE_KEY,
                                  max_size=BaseTerm.DECOMPRESS_BUFFER_CACHE_SIZE)

    @staticmethod
    def clear_decompress_buffer():
        """
        RUS: Очищает буфер, удаляя по указанным ключам.
        """
        _rotate_cache_gen_token(
            DECOMPRESS_GEN_CACHE_KEY,
            BaseTerm.DECOMPRESS_CACHE_TIMEOUT,
            _LOCAL_DECOMPRESS_TREES,
        )
        buf = BaseTerm.get_decompress_buffer()
        keys = buf.get_all()
        buf.clear()
        cache.delete_many(keys)

    @staticmethod
    def cached_decompress(value=None, fix_it=False):
        """
        RUS: Собирает дерево из терминов, применяя к нему ключ кэша и удаляя старый кэш по ключу,
        если он не является акутуальным.
        """
        key = BaseTerm.DECOMPRESS_CACHE_KEY_PATTERN.format(**{
            "value_hash": hash_unsorted_list(value) if value else '',
            "fix_it": 'Y' if fix_it else 'N'
        })
        gen_token = _get_or_init_cache_gen_token(
            DECOMPRESS_GEN_CACHE_KEY,
            BaseTerm.DECOMPRESS_CACHE_TIMEOUT,
            _LOCAL_DECOMPRESS_TREES,
        )
        local_key = (gen_token, key)
        local_tree = _LOCAL_DECOMPRESS_TREES.get(local_key)
        if local_tree is not None:
            return local_tree.deepcopy()

        tree = cache.get(key, None)
        if tree is None:
            tree = BaseTerm.decompress(value=value, fix_it=fix_it)
            cache.set(key, tree, BaseTerm.DECOMPRESS_CACHE_TIMEOUT)
            buf = BaseTerm.get_decompress_buffer()
            old_key = buf.record(key)
            if old_key != buf.empty:
                cache.delete(old_key)
        if len(_LOCAL_DECOMPRESS_TREES) >= 64:
            _LOCAL_DECOMPRESS_TREES.clear()
        _LOCAL_DECOMPRESS_TREES[local_key] = tree.deepcopy()
        return tree

    @staticmethod
    def expand_excluded_term_ids(term_ids):
        """
        RUS: Разворачивает список исключаемых терминов (оператор NOT) в отсортированный
        список ID активных терминов. Для обычных веток включает сам термин и всех его
        активных потомков; для терминов с флагом ``exact_match`` — строго сам термин.
        """
        if not term_ids:
            return []
        pks = uniq([abs(int(x)) for x in term_ids if int(x) != 0])
        if not pks:
            return []
        terms = list(TermModel.objects.active().filter(pk__in=pks))
        if not terms:
            return []
        exact_ids = {
            t.pk for t in terms
            if t.is_leaf_node() or bool(t.system_flags and t.system_flags.exact_match)
        }
        branch_terms = [
            t for t in terms
            if not (t.is_leaf_node() or bool(t.system_flags and t.system_flags.exact_match))
        ]
        expanded = set(exact_ids)
        if branch_terms:
            expanded.update(
                get_queryset_descendants(branch_terms, include_self=True)
                .active()
                .order_by()
                .values_list('id', flat=True)
            )
        return sorted(expanded)

    @staticmethod
    def cached_expand_excluded_term_ids(term_ids):
        """
        RUS: Кэшированное разворачивание исключаемых терминов в буфере декомпрессии
        (автоматически инвалидируется при любом изменении модели Term).
        """
        if not term_ids:
            return []
        pks = uniq([abs(int(x)) for x in term_ids if int(x) != 0])
        if not pks:
            return []
        key = BaseTerm.EXCLUDED_TERMS_CACHE_KEY_PATTERN.format(
            value_hash=hash_unsorted_list(pks),
        )
        expanded = cache.get(key, None)
        if expanded is None:
            expanded = BaseTerm.expand_excluded_term_ids(pks)
            cache.set(key, expanded, BaseTerm.DECOMPRESS_CACHE_TIMEOUT)
            buf = BaseTerm.get_decompress_buffer()
            old_key = buf.record(key)
            if old_key != buf.empty:
                cache.delete(old_key)
        return expanded

    @staticmethod
    def get_children_buffer():
        """
        RUS: Собирает буфер детей с ключом кэша и ограничением максимального размера.
        """
        return RingBuffer.factory(BaseTerm.CHILDREN_BUFFER_CACHE_KEY,
                                  max_size=BaseTerm.CHILDREN_BUFFER_CACHE_SIZE)

    @staticmethod
    def clear_children_buffer():
        """
        RUS: Очищает буфер детей, удаляет кэш по ключам.
        """
        buf = BaseTerm.get_children_buffer()
        keys = buf.get_all()
        buf.clear()
        cache.delete_many(keys)

    @staticmethod
    def get_attribute_ancestors_buffer():
        """
        RUS: Собирает буфер предков с ключом кэша и ограничением максимального размера.
        """
        return RingBuffer.factory(BaseTerm.ATTRIBUTE_ANCESTORS_BUFFER_CACHE_KEY,
                                  max_size=BaseTerm.ATTRIBUTE_ANCESTORS_BUFFER_CACHE_SIZE)

    @staticmethod
    def clear_attribute_ancestors_buffer():
        """
        RUS: Очищает буфер атрибутов предков, удаляет кэш по ключам.
        """
        _rotate_cache_gen_token(
            ATTR_ANCESTORS_GEN_CACHE_KEY,
            BaseTerm.ATTRIBUTE_ANCESTORS_CACHE_TIMEOUT,
            _LOCAL_ATTR_TOPOLOGY,
        )
        buf = BaseTerm.get_attribute_ancestors_buffer()
        keys = buf.get_all()
        buf.clear()
        cache.delete_many(keys)

    @staticmethod
    def get_all_active_characteristics_descendants_ids() -> List[int]:
        """
        RUS: Получает кэшированные id всех характеристик потомков со статусом активен.
        """
        key = BaseTerm.ALL_ACTIVE_CHARACTERISTICS_DESCENDANTS_IDS_CACHE_KEY
        descendants_ids = cache.get(key, None)
        if descendants_ids is None:
            characteristics_queryset = TermModel.objects.active().filter(
                attributes=TermModel.attributes.is_characteristic)
            if characteristics_queryset:
                descendants_ids = list(get_queryset_descendants(
                    characteristics_queryset).active().order_by().values_list('id', flat=True).distinct())
            else:
                descendants_ids = []
            cache.set(key, descendants_ids, BaseTerm.ALL_ATTRIBUTE_DESCENDANTS_IDS_CACHE_TIMEOUT)
        return descendants_ids

    @staticmethod
    def get_all_active_marks_descendants_ids() -> List[int]:
        """
        RUS: Получает кэшированные id всех меток потомков со статусом активен.
        """
        key = BaseTerm.ALL_ACTIVE_MARKS_DESCENDANTS_IDS_CACHE_KEY
        descendants_ids = cache.get(key, None)
        if descendants_ids is None:
            marks_queryset = TermModel.objects.active().filter(attributes=TermModel.attributes.is_mark)
            if marks_queryset:
                descendants_ids = list(get_queryset_descendants(
                    marks_queryset).active().order_by().values_list('id', flat=True).distinct())
            else:
                descendants_ids = []
            cache.set(key, descendants_ids, BaseTerm.ALL_ATTRIBUTE_DESCENDANTS_IDS_CACHE_TIMEOUT)
        return descendants_ids

    @staticmethod
    def get_all_active_root_ids(use_cache=True) -> List[int]:
        """
        RUS: Получает кэшированные id всех пользователей со статусом активен.
        """
        key = BaseTerm.ALL_ACTIVE_ROOT_IDS_CACHE_KEY
        root_ids = cache.get(key, None) if use_cache else None
        if root_ids is None:
            root_ids = list(TermModel.objects.active().filter(parent=None).order_by().values_list('id', flat=True))
            cache.set(key, root_ids, BaseTerm.ALL_ACTIVE_ROOT_IDS_CACHE_TIMEOUT)
        return root_ids

    def get_absolute_url(self, request=None, format=None):
        """
        ENG: Return the absolute URL of a entity.
        RUS: Возвращает абсолютный URL сущности.
        """
        return reverse('edw:{}-detail'.format(self.__class__._meta.model_name.lower()), kwargs={'pk': self.pk},
                       request=request, format=format)

    @staticmethod
    def get_ids_by_slug(slug: str) -> Iterable[int]:
        return TermModel.objects.filter(slug=slug).values_list('id', flat=True)

    @staticmethod
    def get_cached_ids_by_slug(slug: str) -> List[int]:
        key = BaseTerm.IDS_BY_SLUG_CACHE_KEY_PATTERN.format(slug=slug)
        ids = cache.get(key, None)
        if ids is None:
            ids = list(BaseTerm.get_ids_by_slug(slug))
            cache.set(key, ids, BaseTerm.IDS_BY_SLUG_CACHE_TIMEOUT)
        return ids

    @staticmethod
    def normalize_keys(*values: Union[int, str]) -> Set[int]:
        """
        Convert keys *values list (ids & slugs) to relations ids set
        """
        ids, slugs = set(), set()
        for x in values:
            try:
                rel_id = int(x)
            except ValueError:
                # it was a string, not an int. Add value to slugs
                slugs.add(x)
            else:
                ids.add(rel_id)
        for slug in slugs:
            ids.update(BaseTerm.get_cached_ids_by_slug(slug))
        return ids


# ==============================================================================
# TermModel
# ==============================================================================
TermModel = deferred.MaterializedModel(BaseTerm)

