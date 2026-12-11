# -*- coding: utf-8 -*-
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('edw_contracts', '0004_term_exact_match_flag'),
    ]

    operations = [
        migrations.AddField(
            model_name='datamart',
            name='exclude_terms',
            field=models.ManyToManyField(
                blank=True,
                related_name='+',
                to='edw_contracts.term',
                verbose_name='Excluded terms',
            ),
        ),
    ]
