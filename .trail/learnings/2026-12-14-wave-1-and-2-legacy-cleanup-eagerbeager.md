---
title: Wave 1 and 2 legacy cleanup on native django-filter DRF and Django 5
author: Eagerbeager
date: 2026-12-14
branch: mission/edw-modernize
id: l-af7a2593
scope: repo
status: active
src: agent
touches:
  - INSTALL.md
  - MANIFEST.in
  - README.md
  - README.ru.md
  - backend/edw/__init__.py
  - backend/edw/admin/__init__.py
  - backend/edw/admin/base_actions/__init__.py
  - backend/edw/admin/base_actions/update_terms.py
  - backend/edw/admin/boundary.py
  - backend/edw/admin/customer/__init__.py
---

## Decided
- Removed retired auxiliary packages (`backend/email_auth/`, `backend/social_extra/`), storefront auth endpoints (`edw/{urls,views,forms,rest/serializers,signals}/auth.py`, keeping `EDW_REST['enable_auth_urls']` as a backward-compatible `False` no-op), dead vendor static bundles (`jQuery 1.11.1`, `Dropzone 4.3.0`), MySQL 5.x `SHOW SLAVE STATUS` replication commands/tasks/router, E1 contract stubs (`edw_contract_compat.py`, `edw/tests/contract/stubs/`), and Webpack 4 / Babel frontend build files.
- Replaced `djangorestframework-filters` (and the global `django_filters.Filter.__init__` monkey-patch) with native `django_filters.rest_framework` (`django-filter==26.2`), replaced `djangorestframework-recursive` with `edw.rest.serializers.recursive.RecursiveField`, migrated `edw/admin/` from `django-salmonella` to `django-dynamic-raw-id`, replaced `pytils`/`simplejson` with Python 3.12 / Django 5.2 utilities, and fixed `MultiSelectField` for Django 5.2 (`@property def flatchoices` returning `_MSFFlatchoices` with `__bool__ = False` and guarding `self.max_length is not None` before replacing `self.validators[0]`).

## Tried and ruled out
- Porting storefront auth onto `dj-rest-auth`: ruled out because host projects manage authentication in their own Django portal contour, and shipping unused storefront registration/password-reset endpoints inside the MDM library wheel widened attack surface and dependencies without active consumers.
- Calling `MethodFilter.action` unconditionally in `MethodFilter.filter(qs, value)` on `django-filter 26.2`: `FilterSet.filter_queryset()` invokes `.filter(qs, value)` on every declared filter even when `value` is `None` (`EMPTY_VALUES`), unlike legacy `rest_framework_filters`, so `MethodFilter.filter` must return `qs` immediately when `value in EMPTY_VALUES`.

## Watch out
- `edw.tests.contract.app` and `edw.tests.safety_evidence` must remain packaged inside the `edw` wheel (`[tool.setuptools.packages.find]` excludes `sandbox*` and `edw.tests.contract.stubs*` only) because `runtime_tests/` runs against the installed wheel and imports `ContractEntity`, `DataMart`, and `write_post_suite_evidence` from them.
- Even though `django-edw` itself no longer depends on `six`, `python-dateutil==2.9.0.post0` (pulled transitively by `django-filer`) still declares `six>=1.5` in its wheel metadata, so offline hash locks include `six` transitively while dropping `djangorestframework-filters` and `djangorestframework-recursive`.
