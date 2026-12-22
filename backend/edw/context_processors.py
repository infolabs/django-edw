
from django import __version__
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from edw.models.customer import CustomerModel


def customer(request):
    """
    Add the customer to the RequestContext
    """
    if not hasattr(request, 'customer'):
        raise ImproperlyConfigured(
            "The request object does not contain a customer. "
            "Edit your MIDDLEWARE setting to insert 'edw.middleware.CustomerMiddleware'."
        )

    context = {
        'customer': request.customer,
        'site_header': settings.EDW_APP_LABEL.capitalize(),
    }
    if request.user.is_staff:
        try:
            context.update(customer=CustomerModel.objects.get(pk=request.session['emulate_user_id']))
        except (CustomerModel.DoesNotExist, KeyError, AttributeError):
            pass
    return context


def version(request):
    """
    Expose the active Django version string (`DJANGO_VERSION`) to templates.
    """
    return {
        'DJANGO_VERSION': __version__,
    }
