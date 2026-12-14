
from django.urls import include, re_path
from edw import settings as edw_settings
from . import rest_api
from ..views.term import RebuildTermTreeView
from ..views.data_mart import RebuildDataMartTreeView


urlpatterns = ()

if edw_settings.get_rest_setting('enable_rebuild_urls', True):
    urlpatterns = urlpatterns + (
        re_path(r'^rebuild_term_tree/',
            RebuildTermTreeView.as_view(),
            name='rebuild_term_tree'
        ),
        re_path(r'^rebuild_datamart_tree/',
            RebuildDataMartTreeView.as_view(),
            name='rebuild_datamart_tree'
        ),
    )

urlpatterns = urlpatterns + (
    re_path(r'^api/', include(rest_api)),
)
