
from django import get_version
from django.core.exceptions import FieldDoesNotExist
from django.db.models.fields.related import OneToOneRel
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.utils.timezone import localtime
from django.utils.translation import gettext_lazy as _
from django.db import IntegrityError, transaction

from edw import settings as edw_settings

from edw.models.customer import CustomerModel

from .forms import CustomerChangeForm, CustomerCreationForm

IS_DJANGO3 = get_version().startswith('3.')


class CustomerInlineAdmin(admin.StackedInline):
    model = CustomerModel
    fields = ('salutation', 'recognized')

    def get_extra(self, request, obj=None, **kwargs):
        return 0 if obj is None else 1

    def has_add_permission(self, request, obj=None):
        if not IS_DJANGO3:
            return False
        super_ret = super().has_add_permission(request, obj)
        return False if obj is None else super_ret


class CustomerListFilter(admin.SimpleListFilter):
    title = _("Customer State")
    parameter_name = 'custate'

    def lookups(self, request, model_admin):
        return CustomerModel.CUSTOMER_STATES

    def queryset(self, request, queryset):
        raw_val = self.value()
        if raw_val in (None, ''):
            return queryset
        try:
            custate = int(raw_val)
        except (TypeError, ValueError):
            return queryset
        if custate in dict(CustomerModel.CUSTOMER_STATES):
            queryset = queryset.filter(customer__recognized=custate)
        return queryset


class CustomerAdmin(UserAdmin):
    """
        This ModelAdmin class must be registered inside the implementation of this edw.
        """
    form = CustomerChangeForm
    add_form = CustomerCreationForm
    inlines = (CustomerInlineAdmin,)
    list_display = ('username', 'email', 'phone', 'salutation', 'last_name', 'first_name', 'patronymic', 'recognized',
                    'last_access', 'is_unexpired')
    fieldsets = []
    for fieldset in (UserAdmin.fieldsets or ()):
        fs_opts = dict(fieldset[1])
        if fieldset[0] == _('Personal info'):
            fs_opts['fields'] = ('last_name', 'first_name', 'patronymic', 'phone', 'email')
        fieldsets.append((fieldset[0], fs_opts))
    segmentation_list_display = ('get_username',)
    list_filter = tuple(UserAdmin.list_filter) + (CustomerListFilter,)
    readonly_fields = ('last_login', 'date_joined', 'last_access', 'recognized')
    ordering = ('id',)

    class Media:
        js = ('edw/js/admin/customer.js',)

    def get_formsets_with_inlines(self, request, obj=None):
        for inline in self.get_inline_instances(request, obj):
            if isinstance(inline, CustomerInlineAdmin) and obj is None:
                continue
            yield inline.get_formset(request, obj), inline

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj=obj)
        if obj:
            fieldsets[0][1]['fields'] = ('username', 'recognized', 'password',)
            fieldsets[3][1]['fields'] = ('date_joined', 'last_login', 'last_access',)
        return fieldsets

    def to_field_allowed(self, request, to_field):
        opts = self.model._meta
        try:
            field = opts.get_field(to_field)
            if isinstance(field, OneToOneRel) and not hasattr(field, 'primary_key'):
                setattr(field, 'attname', 'id')
                setattr(field, 'primary_key', True)
        except FieldDoesNotExist:
            return False
        return super().to_field_allowed(request, to_field)

    def get_username(self, user):
        if hasattr(user, 'customer'):
            return user.customer.get_username()
        return user.get_username()
    get_username.short_description = _("Username")
    get_username.admin_order_field = 'email'

    def salutation(self, user):
        if hasattr(user, 'customer'):
            return user.customer.get_salutation_display()
        return ''
    salutation.short_description = _("Salutation")
    salutation.admin_order_field = 'customer__salutation'

    def recognized(self, user):
        if hasattr(user, 'customer'):
            state = user.customer.get_recognized_display()
            if user.is_staff:
                state = '{}/{}'.format(state, _("Staff"))
            return state
        return _("User")
    recognized.short_description = _("State")

    def last_access(self, user):
        if hasattr(user, 'customer'):
            return localtime(user.customer.last_access).strftime("%d %B %Y %H:%M:%S")
        return _("No data")
    last_access.short_description = _("Last accessed")
    last_access.admin_order_field = 'customer__last_access'

    def is_unexpired(self, user):
        if hasattr(user, 'customer'):
            return not user.customer.is_expired()
        return True
    is_unexpired.short_description = _("Unexpired")
    is_unexpired.boolean = True

    def save_model(self, request, obj, form, change):
        try:
            with transaction.atomic():
                super().save_model(request, obj, form, change)
        except IntegrityError as e:
            if obj.email is None:
                obj.email = ""
                super().save_model(request, obj, form, change)
            else:
                raise e


class CustomerProxy(get_user_model()):
    """
    Proxy model that places the Customer ModelAdmin into the host EDW app section.
    """
    class Meta:
        proxy = True
        verbose_name = _("Customer")
        verbose_name_plural = _("Customers")
        app_label = edw_settings.APP_LABEL


try:
    admin.site.unregister(get_user_model())
except admin.sites.NotRegistered:
    pass
