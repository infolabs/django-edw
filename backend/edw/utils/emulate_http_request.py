
from urllib.parse import urlparse

from django.contrib.auth.models import AnonymousUser
from django.contrib.sites.shortcuts import get_current_site
from django.http.request import HttpRequest


class EmulateHttpRequest(HttpRequest):
    """
    Use this class to emulate a HttpRequest object, when templates must be rendered
    asynchronously, for instance when an email must be generated out of an Notification object.
    """
    default_user_agent = "Django-EDW/0.2 (+https://github.com/infolabs/django-edw)"
    default_language = "ru"
    default_remote_ip = "127.0.0.1"
    default_method = "GET"

    def current_site(self, is_secure):
        site = get_current_site(None)
        if is_secure:
            return f"https://{site}"
        return f"http://{site}"

    def __init__(self, customer, stored_request, is_secure=True):
        super().__init__()
        stored_request = stored_request or {}
        absolute_base_uri = stored_request.get('absolute_base_uri', None)
        if absolute_base_uri is None:
            absolute_base_uri = self.current_site(is_secure)
        parsedurl = urlparse(absolute_base_uri)
        self.path = self.path_info = parsedurl.path
        self.environ = {}
        self.META['PATH_INFO'] = parsedurl.path
        self.META['SCRIPT_NAME'] = ''
        self.META['HTTP_HOST'] = parsedurl.netloc
        self.META['HTTP_X_FORWARDED_PROTO'] = parsedurl.scheme
        self.META['QUERY_STRING'] = parsedurl.query
        self.META['HTTP_USER_AGENT'] = stored_request.get('user_agent', self.default_user_agent)
        self.META['REMOTE_ADDR'] = stored_request.get('remote_ip', self.default_remote_ip)
        self.method = stored_request.get('method', self.default_method)
        self.LANGUAGE_CODE = self.COOKIES['django_language'] = stored_request.get('language', self.default_language)
        self.customer = customer
        if customer is not None:
            is_anon = customer.is_anonymous() if callable(getattr(customer, 'is_anonymous', None)) else bool(getattr(customer, 'is_anonymous', True))
            self.user = AnonymousUser() if is_anon else customer.user
        else:
            self.user = AnonymousUser()

