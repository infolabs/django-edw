"""DRF API views for `edw.knowledge` mounted under `/edw/api/knowledge/`."""
from __future__ import annotations

from typing import Any

from django.utils.module_loading import import_string
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from edw import settings as edw_settings
from . import conf, indexer, retriever


class EdwKnowledgeBaseAPIView(APIView):
    """Base DRF APIView honouring `EDW_REST['authentication_classes']` and `EDW_KNOWLEDGE['can_search']`."""

    permission_classes = (AllowAny,)

    def get_authenticators(self):
        configured = edw_settings.get_rest_setting("authentication_classes")
        if configured:
            classes = [import_string(c) if isinstance(c, str) else c for c in configured]
            return [cls() for cls in classes]
        return super().get_authenticators()


def _parse_list_param(raw: Any) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, (list, tuple)):
        out: list[str] = []
        for item in raw:
            out.extend(s.strip() for s in str(item).split(",") if s.strip())
        return out
    return [s.strip() for s in str(raw).split(",") if s.strip()]


class KnowledgeSearchView(EdwKnowledgeBaseAPIView):
    """`GET|POST /edw/api/knowledge/search/` — Ontology-grounded Hybrid RAG search."""

    def _execute(self, request, params: dict[str, Any]) -> Response:
        if not conf.can_user_search(request):
            user = getattr(request, "user", None)
            code = (
                status.HTTP_403_FORBIDDEN
                if (user is not None and getattr(user, "is_authenticated", False))
                else status.HTTP_401_UNAUTHORIZED
            )
            return Response({"detail": "Недостаточно прав для поиска по базе знаний."}, status=code)

        query = str(params.get("query") if params.get("query") is not None else (params.get("q") or "")).strip()
        mode = str(params.get("mode") or "auto").strip().lower()
        data_mart = params.get("data_mart")
        kinds = _parse_list_param(params.get("kinds") or params.get("entity_kinds") or params.get("kind"))
        scopes = _parse_list_param(params.get("scopes") or params.get("visibility_scopes") or params.get("scope"))
        terms = _parse_list_param(params.get("terms") or params.get("term_ids"))
        exclude_terms = _parse_list_param(params.get("exclude_terms") or params.get("exclude_term_ids"))
        raw_year_str = str(params.get("year") or "").strip()
        year = int(raw_year_str) if raw_year_str.isdigit() else None
        top_k = int(params.get("top_k") or params.get("limit") or 10)
        page = int(params.get("page") or 1)
        exclude_negated = str(params.get("exclude_negated") or "").lower() in ("1", "true", "yes")
        user = getattr(request, "user", None)
        want_drafts = str(params.get("include_drafts") or "").lower() in ("1", "true", "yes")
        include_drafts = bool(want_drafts and user is not None and getattr(user, "is_staff", False))

        report = retriever.search_knowledge(
            query,
            mode=mode,
            data_mart=data_mart,
            entity_kinds=kinds or None,
            visibility_scopes=scopes or None,
            term_ids=terms or None,
            exclude_term_ids=exclude_terms or None,
            year=year,
            exclude_negated=exclude_negated,
            top_k=top_k,
            page=page,
            include_drafts=include_drafts,
            request=request,
            user=user,
        )
        return Response(report)

    def get(self, request):
        return self._execute(request, request.query_params)

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        return self._execute(request, body)


class KnowledgeStatusView(EdwKnowledgeBaseAPIView):
    """`GET /edw/api/knowledge/status/` — index coverage, vector backend & embedder health."""

    def get(self, request):
        if not conf.can_user_search(request):
            user = getattr(request, "user", None)
            code = (
                status.HTTP_403_FORBIDDEN
                if (user is not None and getattr(user, "is_authenticated", False))
                else status.HTTP_401_UNAUTHORIZED
            )
            return Response({"detail": "Недостаточно прав."}, status=code)
        use_cache = str(request.query_params.get("fresh") or "").lower() not in ("1", "true", "yes")
        return Response(indexer.get_knowledge_status(use_cache=use_cache))
