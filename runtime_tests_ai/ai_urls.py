"""URLconf for the `edw.ai` runtime safety suite."""
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("edw/api/", include("edw.urls.rest_api")),
]
