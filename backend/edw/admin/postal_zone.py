
from django.contrib import admin
from dynamic_raw_id.admin import DynamicRawIDMixin

from edw.models.postal_zone import PostZoneModel


# ===========================================================================================
# PostalZoneAdmin
# ===========================================================================================
class PostalZoneAdmin(DynamicRawIDMixin, admin.ModelAdmin):
    model = PostZoneModel

    list_display = ['name', 'active']

    fields = ['term', 'postal_codes', 'active']

    search_fields = ('term__name', 'postal_codes')

    dynamic_raw_id_fields = ('term',)


admin.site.register(PostZoneModel, PostalZoneAdmin)
