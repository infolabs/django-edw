"""
``rebuild_datamart2``
---------------------

Rebuilds MPTT tree pointers for ``DataMartModel`` via standard ``rebuild()``. Only use in emergencies.
"""

from django.core.management.base import BaseCommand

from edw.models.data_mart import DataMartModel


class Command(BaseCommand):
    help = "Run this manually to rebuild your mptt pointers. Only use in emergencies."

    def handle(self, **options):
        DataMartModel._tree_manager.rebuild()
