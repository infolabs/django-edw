/*
 * Регрессионные тесты модернизированного фронтенда (React 18.3 / React 19 ready):
 * - прямой рендер <Root store={store} /> без внешнего <Provider> (путь src/index.js);
 * - строгая иммутабельность редьюсеров terms / entities;
 * - поддержка отрицательных ID оператора NOT (-221), дефисов сортировки и кириллицы;
 * - сортировка вкладок DataMartsList с непоследовательными значениями order (10, 20, 30);
 * - шаблоны List, Table, Related и генерация HTML балуна карты без react-dom/server.
 */
import assert from 'node:assert/strict';

import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createStore } from 'redux';

import rootReducer from 'reducers';
import Root from 'components/Root';
import DataMartsList from 'components/DataMartsList';
import List from 'components/BaseEntities/List';
import Table from 'components/BaseEntities/Table';
import AbstractMap from 'components/BaseEntities/AbstractMap';
import compareArrays from 'utils/compareArrays';
import parseRequestParams from 'utils/parseRequestParams';
import { addTargetBlankForHtml } from 'utils/htmlChanger';
import GroupTitle from 'components/GroupTitle';
import { setDatamartHash, setSimilar, getDatamartsData } from 'utils/locationHash';
import { optArrToObj, opts2gets } from 'actions/EntitiesActions';
import {
  NOTIFY_LOADING_TERMS,
  FAIL_LOADING_TERMS,
  SET_PREV_TAGGED_ITEMS,
} from 'constants/TermsTree';
import {
  NOTIFY_LOADING_ENTITIES,
  FAIL_LOADING_ENTITIES,
  NOTIFY_LOADING_ENTITY,
  LOAD_ENTITY_INFO,
  FAIL_LOADING_ENTITY,
} from 'constants/Entities';
import { TOGGLE_DROPDOWN, SELECT_DROPDOWN } from 'constants/Dropdown';

import { ENTRY_POINT_ID, ENTITY_NAMES, entitiesPayload, entryPoints } from './fixtures';
import { createEdwStore, fakeDomAttrs, renderWithStore } from './harness';


export default function regressionsTest() {
  const store = createEdwStore();

  // 1. Real browser entry path (<Root store={store} dom_attrs={...} /> WITHOUT outer <Provider>).
  const rootMarkup = renderToStaticMarkup(
    React.createElement(Root, {
      store,
      dom_attrs: fakeDomAttrs({
        'data-entry-points': JSON.stringify(entryPoints),
        'data-selected-entry-point-id': String(ENTRY_POINT_ID),
      }),
    })
  );
  assert.match(rootMarkup, /class="row ex-datamart"/, 'Root без внешнего Provider не отрисовал витрину');
  assert.ok(rootMarkup.includes(ENTITY_NAMES.first), 'Root без внешнего Provider потерял сущности');

  // 2. Reducer immutability checks.
  const prevTree = store.getState().terms.tree;
  store.dispatch({ type: NOTIFY_LOADING_TERMS });
  const loadingTree = store.getState().terms.tree;
  assert.notStrictEqual(prevTree, loadingTree, 'NOTIFY_LOADING_TERMS мутировал state.terms.tree на месте');
  assert.strictEqual(prevTree.loading, false);
  assert.strictEqual(loadingTree.loading, true);

  store.dispatch({ type: FAIL_LOADING_TERMS });
  assert.strictEqual(store.getState().terms.tree.loading, false, 'FAIL_LOADING_TERMS не сбросил loading');

  const prevTagged = store.getState().terms.tagged;
  store.dispatch({ type: SET_PREV_TAGGED_ITEMS });
  assert.notStrictEqual(prevTagged, store.getState().terms.tagged, 'SET_PREV_TAGGED_ITEMS вернул ту же ссылку');

  const prevDropdowns = store.getState().entities.dropdowns;
  const prevOrdering = prevDropdowns.ordering;
  store.dispatch({ type: TOGGLE_DROPDOWN, dropdown_name: 'ordering' });
  const nextDropdowns = store.getState().entities.dropdowns;
  assert.notStrictEqual(prevDropdowns, nextDropdowns);
  assert.notStrictEqual(prevOrdering, nextDropdowns.ordering, 'TOGGLE_DROPDOWN мутировал вложенный Dropdown');
  assert.strictEqual(prevOrdering.open, false);
  assert.strictEqual(nextDropdowns.ordering.open, true);

  store.dispatch({ type: SELECT_DROPDOWN, dropdown_name: 'ordering', selected: 'date' });
  assert.strictEqual(store.getState().entities.dropdowns.ordering.open, false);
  assert.strictEqual(store.getState().entities.dropdowns.ordering.selected, 'по дате');

  // loadingItems lifecycle (must clear after LOAD_ENTITY_INFO and FAIL_LOADING_ENTITY).
  store.dispatch({ type: NOTIFY_LOADING_ENTITY, id: 101 });
  assert.strictEqual(store.getState().entities.loadingItems[101], true);
  store.dispatch({ type: LOAD_ENTITY_INFO, json: { id: 101, characteristics: [], marks: [] } });
  assert.strictEqual(store.getState().entities.loadingItems[101], undefined, 'LOAD_ENTITY_INFO не очистил loadingItems');

  store.dispatch({ type: NOTIFY_LOADING_ENTITY, id: 999 });
  store.dispatch({ type: FAIL_LOADING_ENTITY, id: 999 });
  assert.strictEqual(store.getState().entities.loadingItems[999], undefined, 'FAIL_LOADING_ENTITY не очистил loadingItems');

  store.dispatch({ type: NOTIFY_LOADING_ENTITIES });
  assert.strictEqual(store.getState().entities.loading, true);
  store.dispatch({ type: FAIL_LOADING_ENTITIES });
  assert.strictEqual(store.getState().entities.loading, false);

  // 3. Utils & boolean NOT (-term_id) / hyphen ordering / Cyrillic query parameters.
  const arrA = Object.freeze([10, 2, -221]);
  const arrB = Object.freeze([-221, 10, 2]);
  assert.strictEqual(compareArrays(arrA, arrB), true, 'compareArrays сломался на frozen/отрицательных числах');

  const parsed = parseRequestParams(['terms=51,-221', 'limit=25', 'ordering=-created_at']);
  assert.deepStrictEqual(parsed.term_ids, [51, -221]);
  assert.strictEqual(parsed.limit, 25);
  assert.deepStrictEqual(parsed.options_arr, ['ordering=-created_at']);
  assert.strictEqual(parseRequestParams(['limit=invalid']).limit, -1);

  const optObj = optArrToObj(['ordering=-created_at', 'terms=51,-221', 'search=эпилепсия']);
  assert.strictEqual(optObj.ordering, '-created_at');
  assert.strictEqual(optObj.terms, '51,-221');
  assert.strictEqual(optObj.search, 'эпилепсия');

  const qs = opts2gets({ terms: [51, -221], unused: undefined, emptyNull: null });
  assert.strictEqual(qs, '&terms=51,-221');

  // Hash round-trip with negative term IDs and clean empty-terms reset.
  const prevHistory = globalThis.window.history;
  let capturedUrl = '';
  globalThis.window.history = {
    replaceState(_state, _title, url) {
      capturedUrl = url;
      globalThis.window.location.hash = url.startsWith('#') ? url : '';
    },
  };
  try {
    globalThis.window.location.hash = '';
    setDatamartHash(1, [51, -221], 20);
    assert.strictEqual(capturedUrl, '#~dm1t=51,-221~dm1o=20');
    assert.deepStrictEqual(getDatamartsData()['1'], { terms: [51, -221], offset: 20 });

    // Clearing all terms must not leave stale `~dm1t=` fragments behind.
    setDatamartHash(1, [], 0);
    assert.strictEqual(capturedUrl, '#~dm1o=0');
    setDatamartHash(1, [77], 0);
    assert.strictEqual(capturedUrl, '#~dm1t=77~dm1o=0');

    setSimilar(1, 27241);
    assert.strictEqual(getDatamartsData()['1']?.similar_to, 27241);
    setSimilar(1, '');
    assert.strictEqual(getDatamartsData()['1']?.similar_to, undefined);
  } finally {
    globalThis.window.location.hash = '';
    globalThis.window.history = prevHistory;
  }

  // Tabnabbing protection on target="_blank".
  const safeHtml = addTargetBlankForHtml('<a href="https://example.org">Link</a>');
  assert.match(safeHtml, /target="_blank"/);
  assert.match(safeHtml, /rel="noopener noreferrer"/);

  // 4. DataMartsList with non-consecutive order values (10, 30, 20).
  const multiEntryPoints = {
    a: { id: 'a', name: 'Витрина B', order: 20 },
    b: { id: 'b', name: 'Витрина C', order: 30 },
    c: { id: 'c', name: 'Витрина A', order: 10, url: '/mart/a/' },
  };
  const tabsHtml = renderToStaticMarkup(
    React.createElement(DataMartsList, {
      entry_points: multiEntryPoints,
      entry_point_id: 'c',
      actions: {},
    })
  );
  const idxA = tabsHtml.indexOf('Витрина A');
  const idxB = tabsHtml.indexOf('Витрина B');
  const idxC = tabsHtml.indexOf('Витрина C');
  assert.ok(idxA > -1 && idxA < idxB && idxB < idxC, 'DataMartsList неверно отсортировал непоследовательные order');

  // 5. List, Table, Related, and client-side map balloon HTML builder.
  const state = store.getState();
  const listHtml = renderWithStore(
    store,
    React.createElement(List, {
      items: state.entities.items.objects,
      actions: {},
      loading: false,
      descriptions: state.entities.descriptions,
      meta: state.entities.items.meta,
    })
  );
  assert.match(listHtml, /class="entities list-items"/);
  assert.ok(listHtml.includes(ENTITY_NAMES.first));

  const tableHtml = renderWithStore(
    store,
    React.createElement(Table, {
      items: state.entities.items.objects,
      actions: {},
      loading: false,
      descriptions: state.entities.descriptions,
      meta: {
        ...state.entities.items.meta,
        extra: { table_titles: { entity_name: 'Название', media: 'Медиа', short_marks: 'Метки' } },
      },
    })
  );
  assert.match(tableHtml, /class="ex-base-table"/);
  assert.ok(tableHtml.includes(ENTITY_NAMES.first));

  const mapHelper = new AbstractMap({ items: [], meta: state.entities.items.meta });
  const balloonHtml = mapHelper.assembleInfoHtml(
    entitiesPayload.results.objects[0],
    state.entities.items.meta,
    undefined
  );
  assert.match(balloonHtml, /class="ex-map-info"/);
  assert.ok(balloonHtml.includes('7700000001'));

  // 6. ListItem similarity badge and GroupTitle banner component.
  const simListHtml = renderWithStore(
    store,
    React.createElement(List, {
      items: [
        {
          ...state.entities.items.objects[0],
          similarity: { score: 0.864, score_pct: 86.4 },
        },
      ],
      actions: {},
      loading: false,
      descriptions: state.entities.descriptions,
      meta: state.entities.items.meta,
    })
  );
  assert.match(simListHtml, /class="ex-similarity-badge"/);
  assert.ok(simListHtml.includes('86%'));
  assert.equal(typeof GroupTitle, 'object');

  // 7. Cold-start skeleton preloader (BaseEntities before view_component metadata,
  // TermsTree before LOAD_TERMS_TREE, Statistics spinner, and List/Table empty loading).
  const coldStore = createStore(rootReducer);
  coldStore.dispatch({ type: NOTIFY_LOADING_TERMS });
  coldStore.dispatch({ type: NOTIFY_LOADING_ENTITIES });
  const coldRootHtml = renderToStaticMarkup(
    React.createElement(Root, {
      store: coldStore,
      dom_attrs: fakeDomAttrs({
        'data-entry-points': JSON.stringify(entryPoints),
        'data-selected-entry-point-id': String(ENTRY_POINT_ID),
      }),
    })
  );
  assert.match(coldRootHtml, /ex-state-skeleton/, 'Холодный старт витрины не показал skeleton-прелоадер');
  assert.match(coldRootHtml, /ex-skeleton-tile/, 'Холодный старт BaseEntities без view_component не отрисовал плитки-скелетоны');
  assert.match(coldRootHtml, /ex-skeleton-term/, 'Холодный старт TermsTree не отрисовал скелетоны фасетов');
  assert.match(coldRootHtml, /ex-statistic-loading/, 'Холодный старт Statistics не отрисовал индикатор загрузки');

  const coldListHtml = renderWithStore(
    coldStore,
    React.createElement(List, {
      items: [],
      actions: {},
      loading: true,
      descriptions: state.entities.descriptions,
      meta: {},
    })
  );
  assert.match(coldListHtml, /ex-skeleton-list-item/);

  const coldTableHtml = renderWithStore(
    coldStore,
    React.createElement(Table, {
      items: [],
      actions: {},
      loading: true,
      descriptions: state.entities.descriptions,
      meta: { extra: { table_titles: { entity_name: 'Название', short_marks: 'Метки' } } },
    })
  );
  assert.match(coldTableHtml, /ex-skeleton-table-row/);

  // Failure transitions must clear skeleton states immediately (never stuck).
  coldStore.dispatch({ type: FAIL_LOADING_TERMS });
  coldStore.dispatch({ type: FAIL_LOADING_ENTITIES });
  const failedColdHtml = renderToStaticMarkup(
    React.createElement(Root, {
      store: coldStore,
      dom_attrs: fakeDomAttrs({
        'data-entry-points': JSON.stringify(entryPoints),
        'data-selected-entry-point-id': String(ENTRY_POINT_ID),
      }),
    })
  );
  assert.doesNotMatch(failedColdHtml, /ex-state-skeleton/, 'Skeleton остался висеть после FAIL_LOADING_*');

  // Subsequent loading when items are already rendered must keep real items (no skeleton flash).
  store.dispatch({ type: NOTIFY_LOADING_ENTITIES });
  const warmLoadingHtml = renderWithStore(
    store,
    React.createElement(List, {
      items: state.entities.items.objects,
      actions: {},
      loading: true,
      descriptions: state.entities.descriptions,
      meta: state.entities.items.meta,
    })
  );
  assert.match(warmLoadingHtml, /ex-state-loading/);
  assert.doesNotMatch(warmLoadingHtml, /ex-state-skeleton/, 'Повторная загрузка поверх готовых данных сбросилась в skeleton');
  assert.ok(warmLoadingHtml.includes(ENTITY_NAMES.first));
  store.dispatch({ type: FAIL_LOADING_ENTITIES });

  return 'regressions';
}
