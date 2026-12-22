"""
``rebuild_term2``
-----------------

Rebuilds MPTT tree pointers for ``TermModel`` via ``rebuild2()``. Only use in emergencies.
"""

from django.core.management.base import BaseCommand

from edw.models.term import TermModel


class Command(BaseCommand):
    help = "Run this manually to rebuild your mptt pointers. Only use in emergencies."

    def handle(self, **options):
        TermModel._tree_manager.rebuild2()
