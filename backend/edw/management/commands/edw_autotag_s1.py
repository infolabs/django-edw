"""Management command `edw_autotag_s1`: batch Zero-PII System-One (`Laya S1`) autotagging."""
from __future__ import annotations

from django.core.management.base import BaseCommand

from edw.ai import service
from edw.models.entity import EntityModel


class Command(BaseCommand):
    help = "Batch neuro-symbolic System-One (`Laya S1`) autotagging across EDW Entities."

    def add_arguments(self, parser):
        parser.add_argument("--ids", default="", help="Comma-separated Entity IDs to tag.")
        parser.add_argument("--limit", type=int, default=100, help="Max entities when --ids is not specified.")
        parser.add_argument(
            "--mode",
            choices=("add", "replace"),
            default="add",
            help="'add' appends high-confidence S1 terms; 'replace' overwrites managed taxonomy branches.",
        )
        parser.add_argument(
            "--compile-mode",
            choices=("", "flat", "cascade", "hybrid_rerank"),
            default="",
            help="Optional ontology traversal strategy override.",
        )
        parser.add_argument("--term-roots", default="", help="Comma-separated Term root slugs or paths.")
        parser.add_argument("--min-confidence", type=float, default=None, help="Minimum calibrated confidence (0.30..0.99).")
        parser.add_argument("--record-gold", action="store_true", help="Record resulting terms as Gold AIDecisionTrace.")
        parser.add_argument("--include-inactive", action="store_true", help="Include inactive entities.")
        parser.add_argument("--dry-run", action="store_true", help="Analyze without modifying Entity.terms.")

    def handle(self, *args, **options):
        raw_ids = [s.strip() for s in str(options["ids"] or "").split(",") if s.strip()]
        if raw_ids:
            pks = [int(x) for x in raw_ids]
        else:
            qs = EntityModel.objects.all().order_by("id")
            if not options["include_inactive"]:
                qs = qs.filter(active=True)
            pks = list(qs.values_list("id", flat=True)[: max(1, int(options["limit"]))])

        root_refs = [r.strip() for r in str(options["term_roots"] or "").split(",") if r.strip()] or None
        compile_mode = str(options["compile_mode"] or "").strip() or None
        min_conf = options["min_confidence"]

        if options["dry_run"]:
            for pk in pks:
                ent = EntityModel.objects.filter(pk=pk).first()
                if ent is None:
                    continue
                rep = service.analyze_entity(
                    ent,
                    root_refs=root_refs,
                    mode_override=compile_mode,
                    min_confidence=min_conf,
                    record_decision_trace=False,
                )
                acc = [f"{t['slug']}({t['confidence']:.2f})" for t in rep["terms"] if t.get("accepted")]
                self.stdout.write(f"[dry-run] Entity #{pk} [{rep['backend']} {rep['latency_ms']}ms] -> {', '.join(acc) or '—'}")
            return

        rep = service.bulk_autotag_entities(
            pks,
            replace_branches=(options["mode"] == "replace"),
            min_confidence=min_conf,
            term_roots=root_refs,
            mode_override=compile_mode,
            record_gold_for_live=bool(options["record_gold"]),
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"edw_autotag_s1 done ({', '.join(rep['backends']) or 'S1'}): "
                f"processed={rep['processed']}, updated={rep['updated_entities']}, "
                f"added_terms=+{rep['added_terms_total']}, errors={rep['errors']}"
            )
        )
