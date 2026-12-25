"""Management command `python manage.py rebuild_knowledge_index` (`edw.knowledge`)."""
from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from edw.knowledge import rebuild_knowledge_index


class Command(BaseCommand):
    help = "Rebuild the Ontology-Grounded Hybrid RAG (`edw.knowledge`) chunk & float16 vector index."

    def add_arguments(self, parser):
        parser.add_argument(
            "--kinds",
            default="",
            help="Comma-separated entity_kinds to reindex (default: all configured kinds).",
        )
        parser.add_argument(
            "--no-embed",
            action="store_true",
            help="Build lexical PostgreSQL FTS chunks only without requesting dense embeddings.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Recompute dense embeddings even when content_hash matches existing chunks.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=2,
            help="Embedding sub-batch size (default: 2).",
        )

    def handle(self, *args, **options):
        kinds_raw = str(options.get("kinds") or "").strip()
        kinds = [k.strip() for k in kinds_raw.split(",") if k.strip()] or None
        rep = rebuild_knowledge_index(
            entity_kinds=kinds,
            embed=not bool(options.get("no_embed")),
            force=bool(options.get("force")),
            batch_size=int(options.get("batch_size") or 2),
        )
        self.stdout.write(json.dumps(rep, ensure_ascii=False, indent=2))
