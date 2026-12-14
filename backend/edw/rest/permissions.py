
from rest_framework import permissions


class IsReadOnly(permissions.BasePermission):
    """
    ENG: Style of permission would be to allow full access to authenticated users,
    but allow read-only access to unauthenticated users.
    RUS: Полный доступ к  любому типа объекта в моделях для аутентифицированных пользователей
    и доступ только для чтения неаутентифицированным пользователям.
    """

    def has_object_permission(self, request, view, obj):
        """
        ENG: Read permissions are allowed to any request,
        so we'll always allow GET, HEAD or OPTIONS requests.
        RUS: Аутентифицированные пользователи могут выполнять любой запрос.
        Запросы для неавторизованных пользователей будут разрешены, 
        только если метод запроса является одним из «безопасных» методов: GET, HEAD или OPTIONS.
        """
        return request.method in permissions.SAFE_METHODS

    def has_permission(self, request, view):
        """
        ENG: To implement a custom permission.
        Test if a request is a read operation or a write operation.
        RUS: Для реализации пользовательского разрешения.
        Проверка разрешения запроса (чтение или запись).
        """
        return request.method in permissions.SAFE_METHODS


class IsSuperuserOrReadOnly(IsReadOnly):
    """
    RUS: Правила разрешений для суперпользователей 
    """

    def has_object_permission(self, request, view, obj):
        """
        Полный доступ к  любому типа объекта в моделях для аутентифицированных суперпользователей 
        или суперпользователей со стасусом активен.
        """
        return super().has_object_permission(request, view, obj) or bool(
                request.user and request.user.is_active and request.user.is_superuser)

    def has_permission(self, request, view):
        """
        Разрешает полный доступ для аутентифицированных суперпользователей
        или суперпользователей со стасусом активен на уровне представления.
        """
        return super().has_permission(request, view) or bool(
                request.user and request.user.is_active and request.user.is_superuser)


def get_data_mart_permissions(request):
    """
    Права витрины данных, вычисленные представлением и положенные в GET.

    В query-string значение всегда строка, поэтому доверяем только mapping:
    иначе клиентский параметр ``?_data_mart_permissions=...`` приводил бы к
    ошибке индексации вместо отказа. Возвращает None, если прав нет.
    """
    data_mart_permissions = request.GET.get('_data_mart_permissions', None)
    return data_mart_permissions if isinstance(data_mart_permissions, dict) else None


class IsSuperuserOrDataMartHasOwnerOrReadOnly(IsSuperuserOrReadOnly):
    """
    Разрешает доступ на чтение, либо
    разрешает доступ на редактирование в следующих случаях:
    1. Пользователь - администратор
    2. У витрины данных есть владелец, полномочия проверяются встроенными во вьюв и валидатор механизмами
    """
    def has_object_permission(self, request, view, obj):
        data_mart_permissions = get_data_mart_permissions(request)
        return super().has_object_permission(request, view, obj) or (
            data_mart_permissions is not None and data_mart_permissions.get('has_owner', False))

    def has_permission(self, request, view):
        data_mart_permissions = get_data_mart_permissions(request)
        return super().has_permission(request, view) or (
            data_mart_permissions is not None and data_mart_permissions.get('has_owner', False))


class IsOwnerOrReadOnly(permissions.BasePermission):
    """
    ENG: Object-level permission to only allow owners of an object to edit it.
    Assumes the model instance has an `owner` attribute.
    RUS: Разрешение на уровне объекта, позволяющее только 
    пользователям со статусом "владелец" объекта, изменять его.
    """
    def has_object_permission(self, request, view, obj):
        """
        ENG: Read permissions are allowed to any request,
        so we'll always allow GET, HEAD or OPTIONS requests.
        RUS: Разрешение на чтение для любого типа запроса, 
        только если метод запроса является одним из «безопасных» методов: GET, HEAD или OPTIONS.
        """

        if request.method in permissions.SAFE_METHODS:
            return True

        # Instance must have an attribute named `owner`.
        if hasattr(obj, 'owner'):
            return request.user is not None and obj.owner == request.user
        else:
            return False


class IsOwnerOrStaffOrSuperuser(permissions.BasePermission):
    """
    ENG: Object-level permission to only allow staff, superuser or owner of an object to access it.
    Assumes the model instance has an `owner` attribute.
    RUS: Разрешение на уровне объекта разрешает доступ к объекту только администратору, 
    суперпользователю или владельцу объекта
    """
    def has_object_permission(self, request, view, obj):
        """
        Полный доступ к разрешениям для каждого объекта в моделях для администратора или суперпользователя
        со стасусом активен.
        """
        user = getattr(request, 'user', None)
        if not user:
            return False
        if user.is_active and (user.is_staff or user.is_superuser):
            return True
        # Instance must have an attribute named `owner`.
        return hasattr(obj, 'owner') and obj.owner == user

    def has_permission(self, request, view):
        """
        Разрешает полный доступ для администратора или суперпользователя
        со стасусом активен на уровне представления.
        """
        user = getattr(request, 'user', None)
        return bool(user and user.is_active and (user.is_staff or user.is_superuser))


# Register class only if `filer` installed
try:
    from filer.fields.file import FilerFileField
except (ImportError, RuntimeError):
    pass
else:
    from django.utils import timezone
    from edw import settings as edw_settings

    class IsFilerFileOwnerOrReadOnly(permissions.BasePermission):
        """
        ENG: Object-level permission to only allow owners of an object (or active
        superusers) to edit/delete it, honoring optional
        ``EDW_REST['attachments_delete_grace_seconds']`` on ``DELETE``.
        RUS: Разрешение на уровне объекта, позволяющее владельцу файла (или
        активному суперпользователю) изменять/удалять вложение с учётом
        необязательного окна ``EDW_REST['attachments_delete_grace_seconds']``.
        """

        def has_object_permission(self, request, view, obj):
            if request.method in permissions.SAFE_METHODS:
                return True

            user = getattr(request, 'user', None)
            if user is None or not getattr(user, 'is_authenticated', False):
                return False

            # Instance must have an attribute: `FilerFileField` object.
            filer_obj = None
            for field in obj._meta.fields:
                if isinstance(field, FilerFileField):
                    filer_obj = getattr(obj, field.name)
                    break
            if filer_obj is None:
                return False

            if getattr(user, 'is_active', False) and getattr(user, 'is_superuser', False):
                return True

            if filer_obj.owner != user:
                return False

            if request.method == 'DELETE':
                grace_seconds = edw_settings.get_rest_setting('attachments_delete_grace_seconds')
                if grace_seconds is not None:
                    try:
                        grace_limit = int(grace_seconds)
                    except (TypeError, ValueError):
                        return False
                    if grace_limit <= 0:
                        return False
                    uploaded_at = (
                        getattr(obj, 'created_at', None)
                        or getattr(filer_obj, 'uploaded_at', None)
                    )
                    if uploaded_at is None:
                        return False
                    if (timezone.now() - uploaded_at).total_seconds() > grace_limit:
                        return False

            return True
