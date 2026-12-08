---
title: Term facet cache keys use the query SQL fingerprint and list pages batch-load attributes
author: Eagerbeager
date: 2026-12-08
branch: mission/edw-modernize
id: l-af068bee
scope: repo
status: active
src: agent
touches:
  - backend/edw/models/entity.py
  - backend/edw/models/mixins/term/semantic_rule.py
  - backend/edw/models/rest.py
  - backend/edw/rest/filters/decorators.py
  - backend/edw/rest/filters/entity.py
  - backend/edw/rest/filters/term.py
  - backend/edw/rest/routers.py
  - backend/edw/rest/serializers/data_mart.py
  - backend/edw/rest/serializers/entity.py
  - backend/edw/rest/serializers/term.py
---

## Decided
- `BaseEntityQuerySet._get_terms_ids_cache_key` appends `sha1(db|sql|params)` of `self.order_by().query` (`_get_query_fingerprint`) because the `_cache_key` chain is dropped by every `.filter()`/`.instance_of()`; before the fix `active()` and `unactive()` (and host policy filters such as `entity_queryset_filter`) shared one `e_t_ids` key, so facets could leak between users.
- `get_related_terms_ids` returns `[]` for an empty boundary and `break`s once the semantic boundary is exhausted instead of falling into the unbounded `exclude(term__in=result)` branch.
- `make_leaf_filters` filters a non-leaf selected term by its MPTT range (`tree_id`, `lft` between `lft`..`rght`, `active=True`) inside SQL; it is equivalent to the old `get_descendants(include_self=True).active()` id list (verified on every stand data mart) and removes one query per selected non-leaf term.
- `prefetch_entities_attributes` loads characteristics/marks (and additional ones) for a whole page into the entities' `cached_property` slots; `prefetch_entities_summary` calls the per-model `prefetch_summary_extra(entities, context)` hook. Both run from `EntityBulkListSerializer.to_representation` when the child is an `EntitySummarySerializerBase` and `group_by` is off.

## Tried and ruled out
- Copying `_cache_key` in `_clone()`: a filtered clone would keep claiming the parent's key and serve wrong cached results; the SQL fingerprint is complete by construction.
- Hooking the batch load via `EntitySummarySerializerBase.many_init` / a custom `ListSerializer`: `EntityCommonSerializer.Meta.list_serializer_class = EntityBulkListSerializer`, so `many_init` never returns a plain `ListSerializer`.

## Watch out
- The synthetic ROOT term is an AND rule and ignores leaf children: selecting a top-level term without children produces no semantic filter (`_has_semantic_filters` stays false). Tests need a parent/child pair to get a real filter.
- EDW is PostgreSQL-only from now on (user decision); MySQL-specific code (`force_index`, chunk tuning) is slated for removal in the next phase.
