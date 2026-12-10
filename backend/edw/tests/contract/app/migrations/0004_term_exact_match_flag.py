# -*- coding: utf-8 -*-
import bitfield
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('edw_contracts', '0003_entity_terms_term_entity_index'),
    ]

    operations = [
        migrations.AlterField(
            model_name='term',
            name='system_flags',
            field=bitfield.BitField(
                default=None,
                flags={
                    0: ('delete_restriction', 'Delete restriction'),
                    1: ('change_parent_restriction', 'Change parent restriction'),
                    2: ('change_slug_restriction', 'Change slug restriction'),
                    3: ('change_semantic_rule_restriction', 'Change semantic rule restriction'),
                    4: ('has_child_restriction', 'Has child restriction'),
                    5: ('external_tagging_restriction', 'External tagging restriction'),
                    6: ('exact_match', 'Exact term match (do not include descendants)'),
                },
                null=True,
                verbose_name='system flags',
            ),
        ),
    ]
