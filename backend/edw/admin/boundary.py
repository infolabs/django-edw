
from django.contrib import admin
from edw.models.boundary import BoundaryModel

from dynamic_raw_id.admin import DynamicRawIDMixin


# ===========================================================================================
# BoundaryAdmin
# ===========================================================================================
class BoundaryAdmin(DynamicRawIDMixin, admin.ModelAdmin):
    model = BoundaryModel

    list_display = ['name', 'active']

    fields = ['term', 'order', 'raw_polygons', 'active']

    search_fields = ('term__name', 'raw_polygons')

    dynamic_raw_id_fields = ('term',)


admin.site.register(BoundaryModel, BoundaryAdmin)
