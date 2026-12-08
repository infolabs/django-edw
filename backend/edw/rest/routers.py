# -*- coding: utf-8 -*-
from __future__ import unicode_literals, print_function


from rest_framework.routers import APIRootView
from rest_framework_nested.routers import DefaultRouter, NestedSimpleRouter

from rest_framework_bulk.routes import BulkRouterMixin

from edw import settings as edw_settings


__all__ = [
    'BulkRouterMixin',
    'DefaultBulkRouter',
    'EdwAPIRootView',
    'NestedSimpleBulkRouter',
    'DefaultRouter',
    'NestedSimpleRouter'
]


class EdwAPIRootView(APIRootView):
    """
    API root view aware of ``EDW_REST`` authentication, permission and cache-control settings.
    """

    def get_authenticators(self):
        configured = edw_settings.resolve_rest_classes('authentication_classes')
        if configured is not None:
            return [auth() for auth in configured]
        return super(EdwAPIRootView, self).get_authenticators()

    def get_permissions(self):
        configured = edw_settings.resolve_rest_classes('default_permission_classes')
        if configured is not None:
            return [perm() for perm in configured]
        return super(EdwAPIRootView, self).get_permissions()

    def get_renderers(self):
        configured = edw_settings.resolve_rest_classes('renderer_classes')
        if configured is not None:
            return [renderer() for renderer in configured]
        return super(EdwAPIRootView, self).get_renderers()

    def finalize_response(self, request, response, *args, **kwargs):
        response = super(EdwAPIRootView, self).finalize_response(request, response, *args, **kwargs)
        cache_control = edw_settings.get_rest_setting('cache_control')
        if cache_control and 'Cache-Control' not in response:
            response['Cache-Control'] = cache_control
        return response


class DefaultBulkRouter(BulkRouterMixin, DefaultRouter):
    """
    ENG: This router includes routes for the standard set of list, create, 
    retrieve, update, partial_update and destroy actions, but additionally 
    includes a default API root view, that returns a response containing hyperlinks 
    to all the list views.
    RUS: Маршрутизатор, содержащий маршруты для стандартного набора
    и дополнительно включает в себя корневое представление API по умолчанию.
    """
    APIRootView = EdwAPIRootView


class NestedSimpleBulkRouter(BulkRouterMixin, NestedSimpleRouter):
    """
     ENG: Router and relationship fields for working with nested resources
     RUS: Маршрутизатор и поля отношений для работы с вложенными ресурсами
     """
    pass
