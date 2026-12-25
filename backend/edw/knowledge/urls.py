"""URL routes for `edw.knowledge` mounted under `/edw/api/knowledge/`."""
from __future__ import annotations

from django.urls import path

from . import views

urlpatterns = [
    path("search/", views.KnowledgeSearchView.as_view(), name="edw-knowledge-search"),
    path("status/", views.KnowledgeStatusView.as_view(), name="edw-knowledge-status"),
]
