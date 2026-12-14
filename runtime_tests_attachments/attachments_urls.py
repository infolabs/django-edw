"""URLconf for the Entity attachments runtime safety suite."""

from django.urls import include, path

urlpatterns = [
    path('edw/api/', include('edw.urls.rest_api')),
]
