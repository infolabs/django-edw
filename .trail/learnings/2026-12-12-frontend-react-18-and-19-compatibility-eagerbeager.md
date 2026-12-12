---
title: "Frontend React 18 and 19 compatibility, Provider order, and client bundle hygiene"
author: Eagerbeager
date: 2026-12-12
branch: mission/edw-modernize
id: l-19d310d1
scope: repo
status: active
src: agent
touches:
  - frontend/package.json
  - frontend/src/actions/EntitiesActions.js
  - frontend/src/actions/TermsTreeActions.js
  - frontend/src/components/Aggregation.js
  - frontend/src/components/BaseEntities.js
  - frontend/src/components/BaseEntities/AbstractMap.js
  - frontend/src/components/BaseEntities/List.js
  - frontend/src/components/BaseEntities/ListItemMixin.js
  - frontend/src/components/BaseEntities/Map.js
  - frontend/src/components/BaseEntities/Table.js
---

## Decided
- `BaseRoot` (`frontend/src/components/BaseRoot.js`) renders `<Provider store={store}>` outside `ConnectedBaseRootInner` whenever `props.store` is supplied (`src/index.js`), and omits `static defaultProps` across class extension points (`BaseRoot`, `BaseEntities`, `YMapInner`) for React 19 compatibility.
- Replaced `ReactDOMServer.renderToString` in `frontend/src/components/BaseEntities/YMap.js` with `AbstractMap.prototype.assembleInfoHtml` so `react-dom/server` is not pulled into the browser IIFE bundle (`472,838 -> 409,925` bytes, `-13.3%`).
- Replaced the global leaky `inFetch` counter in `frontend/src/actions/EntitiesActions.js` with per-DataMart sequence tracking + `AbortController` and `FAIL_LOADING_*` recovery actions, and preserved negative term IDs (`-id` for boolean `NOT`), hyphens (`ordering=-field`), and Cyrillic parameters across `optArrToObj`, `parseRequestParams`, and `locationHash`.

## Tried and ruled out
- Leaving `export default connect(...)(BaseRoot)` outside `<Provider store={store}>`: worked only under legacy `react-redux@5` `props.store` fallback (and when test `harness.js` added an extra outer `<Provider>`), crashing under `react-redux@8+` on the real `src/index.js` path.

## Watch out
- Any change to `frontend/src` or `frontend/less` changes the deterministic esbuild output `backend/edw/static/edw/js/bundle.js`; always rebuild deterministically via `node frontend/scripts/build.mjs` against the offline `edw-frontend/node_modules` and update `frontend_bundle.sha256` in `scripts/safety-inputs.json`.
