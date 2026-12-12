# -*- coding: utf-8 -*-
"""
RUS: Операции миграций EDW для материализованных моделей проекта.

Связь `Entity.terms` — автоматическая M2M-модель, у неё нельзя объявить `Meta.indexes`,
поэтому дополнительный индекс создаётся операцией миграции в приложении проекта::

    from edw.models.migration_operations import entity_terms_term_index

    class Migration(migrations.Migration):
        dependencies = [('myapp', '0001_initial')]
        operations = [entity_terms_term_index('myapp', 'Entity')]
"""
from __future__ import unicode_literals

import hashlib

from django.db import migrations


def _entity_terms_index_names(apps, app_label, model_name):
    model = apps.get_model(app_label, model_name)
    field = model._meta.get_field('terms')
    through = field.remote_field.through
    table = through._meta.db_table
    term_column = through._meta.get_field(field.m2m_reverse_field_name()).column
    entity_column = through._meta.get_field(field.m2m_field_name()).column
    name = '{}_term_entity_idx'.format(table)
    if len(name) > 63:  # предел длины идентификатора PostgreSQL
        name = '{}_{}_te_idx'.format(table[:46], hashlib.md5(table.encode('utf-8')).hexdigest()[:8])
    return table, term_column, entity_column, name


def entity_terms_term_index(app_label, model_name, concurrently=False):
    """
    RUS: Составной индекс `(term_id, entity_id)` на связи «объект–термин».

    Поиск фасетов (`get_related_terms_ids`: `DISTINCT term_id ... WHERE term_id IN (граница)`)
    читает связи только из индекса (Index Only Scan): на 1 млн объектов и 7,7 млн связей —
    в 2 раза быстрее, чем по одиночному индексу `term_id` с чтением таблицы.
    `concurrently=True` (только PostgreSQL) не блокирует запись в большую таблицу;
    миграция с таким индексом должна иметь `atomic = False`.
    """
    def forwards(apps, schema_editor):
        table, term_column, entity_column, name = _entity_terms_index_names(apps, app_label, model_name)
        qn = schema_editor.quote_name
        concurrent = 'CONCURRENTLY ' if concurrently and schema_editor.connection.vendor == 'postgresql' else ''
        schema_editor.execute('CREATE INDEX {}IF NOT EXISTS {} ON {} ({}, {})'.format(
            concurrent, qn(name), qn(table), qn(term_column), qn(entity_column)))

    def backwards(apps, schema_editor):
        name = _entity_terms_index_names(apps, app_label, model_name)[3]
        schema_editor.execute('DROP INDEX IF EXISTS {}'.format(schema_editor.quote_name(name)))

    return migrations.RunPython(forwards, backwards, elidable=False)


def _term_fts_index_names(apps, app_label, model_name):
    model = apps.get_model(app_label, model_name)
    table = model._meta.db_table
    slug_col = model._meta.get_field('slug').column
    name_col = model._meta.get_field('name').column
    path_col = model._meta.get_field('path').column
    idx_name = '{}_edw_fts_gin_idx'.format(table)
    if len(idx_name) > 63:
        idx_name = '{}_{}_fts_idx'.format(table[:45], hashlib.md5(table.encode('utf-8')).hexdigest()[:8])
    return table, slug_col, name_col, path_col, idx_name


def term_fts_index(app_label, model_name='Term', concurrently=False):
    """
    RUS: Функциональный GIN-индекс полнотекстового поиска PostgreSQL (RU + EN + slug/path)
    для материализованной модели термина без сторонних ``pg_extension`` и без изменения схемы колонок.
    На SQLite операция безопасно пропускается.
    """
    def forwards(apps, schema_editor):
        if schema_editor.connection.vendor != 'postgresql':
            return
        table, slug_col, name_col, path_col, idx_name = _term_fts_index_names(apps, app_label, model_name)
        qn = schema_editor.quote_name
        concurrent = 'CONCURRENTLY ' if concurrently else ''
        expr = (
            "(setweight(to_tsvector('simple'::regconfig, coalesce({slug}, '')), 'A') || "
            "setweight(to_tsvector('russian'::regconfig, translate(coalesce({name}, ''), 'Ёё', 'ее')), 'B') || "
            "setweight(to_tsvector('english'::regconfig, coalesce({name}, '')), 'B') || "
            "setweight(to_tsvector('simple'::regconfig, coalesce({path}, '')), 'C'))"
        ).format(
            slug=qn(slug_col),
            name=qn(name_col),
            path=qn(path_col),
        )
        schema_editor.execute(
            'CREATE INDEX {concurrent}IF NOT EXISTS {idx} ON {table} USING gin ({expr})'.format(
                concurrent=concurrent,
                idx=qn(idx_name),
                table=qn(table),
                expr=expr,
            )
        )

    def backwards(apps, schema_editor):
        if schema_editor.connection.vendor != 'postgresql':
            return
        idx_name = _term_fts_index_names(apps, app_label, model_name)[4]
        concurrent = 'CONCURRENTLY ' if concurrently else ''
        schema_editor.execute(
            'DROP INDEX {concurrent}IF EXISTS {idx}'.format(
                concurrent=concurrent,
                idx=schema_editor.quote_name(idx_name),
            )
        )

    return migrations.RunPython(forwards, backwards, elidable=False)

