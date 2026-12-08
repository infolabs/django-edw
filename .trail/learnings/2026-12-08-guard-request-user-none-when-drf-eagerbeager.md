---
title: Guard request.user=None when DRF UNAUTHENTICATED_USER is None
author: Eagerbeager
date: 2026-12-08
branch: mission/edw-modernize
id: l-3e51a330
scope: repo
status: active
src: agent
touches:
  - backend/edw/views/entity.py
  - backend/edw/rest/permissions.py
  - backend/edw/models/data_mart.py
  - backend/edw/models/customer.py
  - backend/edw/rest/templatetags.py
  - backend/edw/rest/serializers/filer_fields.py
  - backend/edw/views/auth.py
---

## Decided
- `EntityViewSet.initial` calls `super().initial(request, *args, **kwargs)` before inspecting `request.user` (so DRF authentication and permission checks run first) and guards `getattr(request, 'user', None)`.
- All `edw.rest.permissions` classes (`IsSuperuserOrReadOnly`, `IsOwnerOrReadOnly`, `IsOwnerOrStaffOrSuperuser`, `IsFilerFileOwnerOrReadOnly`), `BaseDataMart.get_permissions_from_request`, `CustomerManager`, `BaseFilerFileField.get_owner`, `BaseRetrieveDataTag.initialize`, and `edw.views.auth` explicitly check `user is not None`.

## Tried and ruled out
- Comparing `obj.owner == request.user` without checking `request.user is not None` in `IsOwnerOrReadOnly` / `IsOwnerOrStaffOrSuperuser` / `IsFilerFileOwnerOrReadOnly`: when a project sets `REST_FRAMEWORK['UNAUTHENTICATED_USER'] = None` and `obj.owner` is `None`, `None == None` would otherwise evaluate to `True`.

## Watch out
- Hardened downstream projects (such as GoGen MDM) configure `REST_FRAMEWORK['UNAUTHENTICATED_USER'] = None`, making `request.user` `None` instead of `AnonymousUser` on unauthenticated API calls.
