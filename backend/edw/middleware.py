from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponseRedirect, Http404
from django.utils.functional import SimpleLazyObject
from edw.models.customer import CustomerModel
from edw import settings as edw_settings

def get_customer(request, force=False):
    if force or not hasattr(request, '_cached_customer'):
        request._cached_customer = CustomerModel.objects.get_from_request(request)
    return request._cached_customer


class CustomerMiddleware:
    def __init__(self, get_response=None):
        self.get_response = get_response

    def __call__(self, request):
        self.process_request(request)
        response = self.get_response(request)
        response = self.process_response(request, response)
        return response

    def process_request(self, request):
        if not hasattr(request, 'session'):
            raise ImproperlyConfigured(
                "The django-edw middleware requires session middleware to be installed. "
                "Edit your MIDDLEWARE setting to insert 'django.contrib.sessions.middleware.SessionMiddleware'."
            )
        if not hasattr(request, 'user'):
            raise ImproperlyConfigured(
                "The django-edw middleware requires authentication middleware to be installed. "
                "Edit your MIDDLEWARE setting to insert 'django.contrib.auth.middleware.AuthenticationMiddleware'."
            )
        request.customer = SimpleLazyObject(lambda: get_customer(request))

    def process_response(self, request, response):
        content_type = response.get('content-type')
        try:
            if content_type.startswith('text/html') and response.status_code == 401:
                if edw_settings.UNAUTHORIZED_REDIRECT:
                    return HttpResponseRedirect(f'{edw_settings.UNAUTHORIZED_LOGIN_URL}?next={request.get_full_path()}')
                else:
                    raise Http404
        except AttributeError:
            pass
        return response
