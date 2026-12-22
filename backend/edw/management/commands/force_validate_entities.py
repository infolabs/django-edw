"""
``force_validate_entities``
---------------------------

Re-saves all entities with ``force_validate_terms=True`` (for initial or batch system-term synchronization).
"""

from django.core.management.base import BaseCommand

from edw.models.entity import EntityModel


class Command(BaseCommand):
    help = "Run this manually to save all entities with force validate"

    def handle(self, **options):
        print("Save all entities with force validate terms")
        all_entities = EntityModel.objects.all()
        for entity in all_entities:
            entity.save(force_validate_terms=True, bulk_force_validate_terms=True)
