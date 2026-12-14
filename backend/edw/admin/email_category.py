
from django.contrib import admin
from dynamic_raw_id.admin import DynamicRawIDMixin

from edw.models.email_category import EmailCategoryModel


# ===========================================================================================
# EmailCategoryAdmin
# ===========================================================================================
class EmailCategoryAdmin(DynamicRawIDMixin, admin.ModelAdmin):
    model = EmailCategoryModel

    list_display = ['name', 'active']

    fields = ['term', 'email_masks', 'active']

    search_fields = ('term__name', 'email_masks')

    dynamic_raw_id_fields = ('term',)


admin.site.register(EmailCategoryModel, EmailCategoryAdmin)
