"""E9/R5: URLconf for the write-alias regression gate (real EDW router only)."""

from django.urls import include, path

urlpatterns = [
    path('edw/api/', include('edw.urls.rest_api')),
]
