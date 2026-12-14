
from django.utils.text import slugify as _django_slugify
from celery import shared_task

_CYRILLIC_TRANSLIT = str.maketrans({
    'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'yo',
    'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'j', 'к': 'k', 'л': 'l', 'м': 'm',
    'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
    'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'shch',
    'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
})


def slugify(value):
    return _django_slugify(str(value or '').lower().translate(_CYRILLIC_TRANSLIT))

from edw.models.entity import EntityModel
from edw.models.term import TermModel
from edw.models.defaults.mapping import AdditionalEntityCharacteristicOrMark


@shared_task(name='entities_make_terms_by_additional_attrs')
def entities_make_terms_by_additional_attrs(entities_ids, **kwargs):
    does_not_exist_entities_ids = []

    entities = EntityModel.objects.filter(id__in=entities_ids)
    existing_entities_ids = [i.id for i in entities]
    does_not_exist_entities_ids.extend(
        list(
            set(entities_ids) - set(existing_entities_ids)
        )
    )

    for e in entities:
        additional_characteristics_or_marks = AdditionalEntityCharacteristicOrMark.objects.filter(entity__id=e.id)
        if additional_characteristics_or_marks:
            for characteristic_or_mark in additional_characteristics_or_marks:
                values_terms_map = {x['name']: x['id'] for x in reversed(
                    characteristic_or_mark.term.get_descendants(include_self=False).values('id', 'name'))}
                if not characteristic_or_mark.value in values_terms_map:
                    try:
                        TermModel.objects.create(
                            name=characteristic_or_mark.value,
                            slug=slugify(characteristic_or_mark.value),
                            parent=characteristic_or_mark.term
                        )
                    except Exception as e:
                        # todo: сделать нормальнй эксепшн
                        print(e)

    return {
        'existing_entities_ids': existing_entities_ids,
        'does_not_exist_entities_ids': does_not_exist_entities_ids
    }
