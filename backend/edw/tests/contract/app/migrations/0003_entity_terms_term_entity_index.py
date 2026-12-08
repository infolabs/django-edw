from django.db import migrations

from edw.models.migration_operations import entity_terms_term_index


class Migration(migrations.Migration):

    dependencies = [
        ('edw_contracts', '0002_fastdeleteprobe_protectedprobe_unknowneffectprobe'),
    ]

    operations = [
        entity_terms_term_index('edw_contracts', 'ContractEntity'),
    ]
