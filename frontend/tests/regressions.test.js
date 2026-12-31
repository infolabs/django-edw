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
import Tile from 'components/BaseEntities/Tile';
import Table from 'components/BaseEntities/Table';
import TermsTreeItem from 'components/TermsTreeItem';
import DateRangeFilter, { resolveDateFilterMode } from 'components/DateRangeFilter';
import { treeHasCalendarTerms } from 'components/TermsTree';
import tr from 'utils/i18n';
import AbstractMap from 'components/BaseEntities/AbstractMap';
import compareArrays from 'utils/compareArrays';
import parseRequestParams from 'utils/parseRequestParams';
import { addTargetBlankForHtml } from 'utils/htmlChanger';
import GroupTitle from 'components/GroupTitle';
import { setDatamartHash, setDateRangeHash, setSimilar, getDatamartsData, getQueryDateRange } from 'utils/locationHash';
import { optArrToObj, opts2gets, resolveEntityDetailUrl } from 'actions/EntitiesActions';
import {
  NOTIFY_LOADING_TERMS,
  FAIL_LOADING_TERMS,
  SET_PREV_TAGGED_ITEMS,
  SEMANTIC_RULE_XOR,
  STRUCTURE_LIMB,
  TOGGLE_TERM,
  TOGGLE_EXCLUDE_TERM,
  LOAD_TERMS_TREE,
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

    setDateRangeHash(68, '2021-01-01', '2024-12-31', 0);
    const parsedDateHash = getDatamartsData()['68'] || {};
    assert.strictEqual(parsedDateHash.date_from, '2021-01-01');
    assert.strictEqual(parsedDateHash.date_to, '2024-12-31');
    assert.strictEqual(getDatamartsData()['68d'], undefined);
    setDateRangeHash(68, '', '', 0);
    assert.strictEqual(getDatamartsData()['68']?.date_from, undefined);
    assert.strictEqual(getDatamartsData()['68']?.date_to, undefined);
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

  // 8. Tile .ex-media-stage, clean domain URL chips (belnovosti.ru ↗), and suppression of empty .ex-empty wrappers.
  const urlEntity = {
    ...state.entities.items.objects[0],
    id: 99999,
    short_characteristics: [
      { name: 'Тематика', path: 'publication-subject/smi', values: ['СМИ'], view_class: [] },
      { name: 'Адрес сайта', path: 'adres-sajta', values: ['https://www.belnovosti.ru/'], view_class: [] },
    ],
  };
  const tileUrlHtml = renderWithStore(
    store,
    React.createElement(Tile, {
      items: [urlEntity],
      actions: {},
      loading: false,
      descriptions: state.entities.descriptions,
      meta: state.entities.items.meta,
    })
  );
  assert.match(tileUrlHtml, /class="ex-media-stage"/, 'Tile не обернул медиа и шторку в .ex-media-stage');
  assert.match(tileUrlHtml, /is-url-chip/, 'URL-атрибут не помечен классом .is-url-chip');
  assert.ok(tileUrlHtml.includes('>belnovosti.ru<'), 'Домен URL-атрибута не сокращён до belnovosti.ru');

  const hiddenOnlyWrapper = {
    id: 999,
    isVisible: () => false,
    view_class: '',
    children: [
      { id: 1001, name: 'Служебный', slug: 'sys', view_class: 'hide-in-tree', isVisible: () => true, children: [] },
    ],
  };
  const hiddenWrapperHtml = renderToStaticMarkup(
    React.createElement(TermsTreeItem, {
      term: hiddenOnlyWrapper,
      details: {},
      tagged: { items: [], excluded: {}, isAnyTagged: () => false, isAncestorTagged: () => false },
      expanded: {},
      infoExpanded: {},
      realPotential: { has_metadata: false, rils: {}, pots: {} },
      filterQuery: '',
      actions: {},
    })
  );
  assert.strictEqual(hiddenWrapperHtml, '', 'Невидимая обёртка только со скрытыми детьми отрисовала лишний <li class="ex-empty">');

  // 9. XOR unselected radio siblings must never receive .is-descendant-included (square inside circle),
  // and centralized Russian i18n tr() must translate all UI strings under <html lang="ru"> even with identity gettext.
  const xorParent = { semantic_rule: 20, isLimbOrAnd: () => true, children: [] };
  const xorActivePeer = { id: 62, parent: xorParent, isLimbOrAnd: () => false, children: [] };
  const xorSibling = {
    id: 2001,
    name: 'ОСК',
    slug: 'osk',
    semantic_rule: 10,
    parent: xorParent, // parent limb is SEMANTIC_RULE_XOR with peer 62 selected
    structure: 'branch',
    view_class: '',
    is_leaf: true,
    children: [],
    isVisible: () => true,
    isLimbOrAnd: () => false,
  };
  xorParent.children = [xorActivePeer, xorSibling];
  const xorSiblingHtml = renderToStaticMarkup(
    React.createElement(TermsTreeItem, {
      term: xorSibling,
      details: {},
      tagged: {
        62: true,
        items: [62, 112],
        excluded: {},
        isAnyTagged: () => true,
        isAncestorTagged: () => true,
        hasTaggedDescendant: () => false,
      },
      expanded: {},
      infoExpanded: {},
      realPotential: { has_metadata: false, rils: {}, pots: {} },
      filterQuery: '',
      actions: {},
    })
  );
  assert.match(xorSiblingHtml, /is-radio/, 'XOR-элемент не отрисован как radio');
  assert.match(xorSiblingHtml, /role="radio"/, 'XOR-элемент рубрикатора не имеет role="radio"');
  assert.match(xorSiblingHtml, /aria-checked="false"/, 'XOR-элемент рубрикатора не имеет aria-checked');
  assert.doesNotMatch(xorSiblingHtml, /is-descendant-included/, 'Невыбранный XOR-элемент получил квадратный маркер .is-descendant-included');

  assert.match(rootMarkup, /role="checkbox"/, 'Чекбоксы рубрикатора не имеют семантической роли role="checkbox"');
  assert.match(rootMarkup, /aria-pressed="true"/, 'Активная кнопка переключателя вида не имеет aria-pressed="true"');
  assert.match(rootMarkup, /aria-haspopup="listbox"/, 'Триггер Dropdown не имеет aria-haspopup="listbox"');
  assert.match(rootMarkup, /aria-current="page"/, 'Активная страница пагинатора не имеет aria-current="page"');

  const prevDoc = global.document;
  try {
    global.document = { documentElement: { lang: 'ru' } };
    assert.strictEqual(tr('Selected'), 'Выбрано');
    assert.strictEqual(tr('Loading...'), 'Загрузка…');
    assert.strictEqual(tr('Search rubrics...'), 'Поиск по рубрикам…');
    assert.strictEqual(tr('Reset'), 'Сбросить');
    assert.strictEqual(tr('Reset all filters'), 'Сбросить все фильтры');
    assert.strictEqual(tr('Clear search'), 'Очистить поиск');
    assert.strictEqual(tr('Reset section filter'), 'Сбросить фильтр раздела');
    assert.strictEqual(tr('from'), 'из');
    assert.strictEqual(tr('All'), 'Все');
  } finally {
    if (prevDoc === undefined) {
      delete global.document;
    } else {
      global.document = prevDoc;
    }
  }

  // 10. List hover stability: empty short_marks must NEVER inject <ul class="ex-tags"> when descriptions.opened[id]=true,
  // and resolveEntityDetailUrl must map non-API frontend entity_url (.html) to /edw/api/entities/{id}.json (avoiding 404 on hover).
  const marklessEntity = {
    ...urlEntity,
    id: 890,
    entity_name: 'Белновости',
    entity_url: 'http://127.0.0.1:8010/sozdaem/smi/890.html',
    short_marks: [],
  };
  const openedDescriptions = {
    ...state.entities.descriptions,
    opened: { 890: true },
  };
  const hoveredListHtml = renderWithStore(
    store,
    React.createElement(List, {
      items: [marklessEntity],
      actions: {},
      loading: false,
      descriptions: openedDescriptions,
      meta: state.entities.items.meta,
    })
  );
  assert.doesNotMatch(hoveredListHtml, /class="ex-tags"/, 'Пустой short_marks отрисовал <ul class="ex-tags"> и вызвал скачок текста при hover');
  assert.strictEqual(
    resolveEntityDetailUrl(marklessEntity),
    '/edw/api/entities/890.json',
    'resolveEntityDetailUrl не направил frontend .html ссылку на /edw/api/entities/890.json'
  );

  // 11. GoGen DateRangeFilter: auto-detection & hiding of added-year/added-month/added-day branches,
  // URL hash df=/dt= serialization, and rendering of presets + non-linear dual-thumb slider + date inputs.
  const calendarRoot = {
    id: null,
    isVisible: () => false,
    children: [
      { id: 1, slug: 'added-year', name: 'Год', view_class: '', isVisible: () => true, isLimbOrAnd: () => true, children: [] },
      { id: 2, slug: 'added-month', name: 'Месяц', view_class: '', isVisible: () => true, isLimbOrAnd: () => true, children: [] },
      { id: 15, slug: 'added-day', name: 'День', view_class: '', isVisible: () => true, isLimbOrAnd: () => true, children: [] },
      { id: 136, slug: 'publication-subject', name: 'Тематика', view_class: '', isVisible: () => true, isLimbOrAnd: () => true, children: [] },
    ],
  };
  assert.strictEqual(treeHasCalendarTerms(calendarRoot), true, 'treeHasCalendarTerms не обнаружил ветки added-year/month/day');
  const hiddenCalTreeHtml = renderToStaticMarkup(
    React.createElement(TermsTreeItem, {
      term: calendarRoot,
      details: {},
      tagged: { items: [], excluded: {}, isAnyTagged: () => false, isAncestorTagged: () => false },
      expanded: {},
      infoExpanded: {},
      realPotential: { has_metadata: false, rils: {}, pots: {} },
      filterQuery: '',
      hideCalendarTerms: true,
      actions: {},
    })
  );
  assert.doesNotMatch(hiddenCalTreeHtml, /added-year|added-month|added-day/, 'Ветки Год/Месяц/День не скрылись при hideCalendarTerms=true');
  assert.match(hiddenCalTreeHtml, /Тематика/, 'Некалендарная ветка Тематика пропала при hideCalendarTerms=true');

  const dateFilterHtml = renderToStaticMarkup(
    React.createElement(DateRangeFilter, {
      dateBounds: {
        min: '2021-05-12',
        max: '2026-12-16',
        label: 'Период публикации',
        years: [
          { year: 2026, count: 14, from: '2026-01-01', to: '2026-12-31' },
          { year: 2025, count: 22, from: '2025-01-01', to: '2025-12-31' },
          { year: 2024, count: 9, from: '2024-01-01', to: '2024-12-31' },
        ],
        histogram: [
          { from: '2024-01-01', to: '2024-12-31', label: '2024', count: 9 },
          { from: '2025-01-01', to: '2025-12-31', label: '2025', count: 22 },
          { from: '2026-01-01', to: '2026-12-31', label: '2026', count: 14 },
        ],
      },
      layout: 'toolbar',
      labelOverride: 'Хронология публикаций',
      dateFrom: '2025-01-01',
      dateTo: '2025-12-31',
      onChange: () => {},
    })
  );
  assert.match(dateFilterHtml, /dm-date-filter--toolbar/, 'DateRangeFilter не применил модификатор .dm-date-filter--toolbar');
  assert.match(dateFilterHtml, /Хронология публикаций/, 'DateRangeFilter не применил labelOverride');
  assert.match(dateFilterHtml, /dm-date-year-chip is-active/, 'DateRangeFilter не подсветил активный чип 2025 года');
  assert.match(dateFilterHtml, /dm-date-histogram/, 'DateRangeFilter не отрендерил шкалу плотности .dm-date-histogram');
  assert.match(dateFilterHtml, /dm-range-input is-min/, 'DateRangeFilter не отрендерил dual-thumb слайдер');

  assert.strictEqual(
    resolveDateFilterMode({ component_attrs: { 'data-date-filter': 'auto' }, hideSidebar: true }),
    'toolbar',
    'resolveDateFilterMode(auto, hideSidebar=true) должен повышать режим до toolbar'
  );
  assert.strictEqual(
    resolveDateFilterMode({ component_attrs: { 'data-date-filter': 'sidebar' }, hideSidebar: false }),
    'sidebar',
    'resolveDateFilterMode(sidebar, hideSidebar=false) должен возвращать sidebar'
  );
  assert.deepStrictEqual(
    getQueryDateRange('?year=2025'),
    { date_from: '2025-01-01', date_to: '2025-12-31' },
    'getQueryDateRange(?year=2025) должен разворачивать год в границы 01-01..12-31'
  );

  // 12. XOR facet items must render the [−] exclude button and clear positive XOR siblings on exclusion.
  const xorStore = createStore(rootReducer);
  xorStore.dispatch({
    type: LOAD_TERMS_TREE,
    json: [
      {
        id: 700,
        slug: 'genre',
        name: 'Жанр',
        semantic_rule: SEMANTIC_RULE_XOR,
        structure: STRUCTURE_LIMB,
        specification_mode: 10,
        is_leaf: false,
        view_class: null,
        children: [
          { id: 701, slug: 'article', name: 'Статья', semantic_rule: 10, structure: null, specification_mode: 10, is_leaf: true, view_class: null, children: [] },
          { id: 702, slug: 'analysis', name: 'Разбор', semantic_rule: 10, structure: null, specification_mode: 10, is_leaf: true, view_class: null, children: [] },
          { id: 703, slug: 'interview', name: 'Интервью', semantic_rule: 10, structure: null, specification_mode: 10, is_leaf: true, view_class: null, children: [] },
        ],
      },
    ],
  });
  const xorLimb = xorStore.getState().terms.tree.root.children[0];
  const [opt701, opt702, opt703] = xorLimb.children;
  const xorHtml = renderToStaticMarkup(
    React.createElement(TermsTreeItem, {
      term: xorLimb,
      details: {},
      tagged: xorStore.getState().terms.tagged,
      expanded: { 700: true },
      infoExpanded: {},
      realPotential: { has_metadata: false, rils: {}, pots: {} },
      filterQuery: '',
      actions: {},
    })
  );
  assert.match(xorHtml, /dm-facet-excl-btn/, 'XOR-рубрики должны рендерить кнопку исключения [−]');
  assert.match(
    xorHtml,
    /data-slug="article"[^>]*><div class="dm-facet-row is-xor-item is-descendant-included"/,
    'При активном «Все» все доступные XOR-опции участвуют в отборе (is-descendant-included)'
  );
  assert.match(
    xorHtml,
    /data-slug="analysis"[^>]*><div class="dm-facet-row is-xor-item is-descendant-included"/,
    'При активном «Все» все доступные XOR-опции участвуют в отборе (is-descendant-included)'
  );

  // Zero-match XOR options (is-dimmed / !rils[id]) must NOT show is-descendant-included.
  const xorDimmedHtml = renderToStaticMarkup(
    React.createElement(TermsTreeItem, {
      term: xorLimb,
      details: {},
      tagged: xorStore.getState().terms.tagged,
      expanded: { 700: true },
      infoExpanded: {},
      realPotential: { has_metadata: true, rils: { 701: true }, pots: { 701: true } },
      filterQuery: '',
      actions: {},
    })
  );
  assert.match(
    xorDimmedHtml,
    /data-slug="article"[^>]*><div class="dm-facet-row is-xor-item is-descendant-included"/,
    'Присутствующая в срезе XOR-опция (rils=true) должна сохранять is-descendant-included'
  );
  assert.match(
    xorDimmedHtml,
    /data-slug="analysis"[^>]*><div class="dm-facet-row is-xor-item is-dimmed"/,
    'XOR-опция с 0 записей в срезе (!rils) не должна подсвечиваться is-descendant-included'
  );

  // Positive selection of 701, then excluding 702 must clear +701 while keeping -702 (and allow -703 alongside -702).
  xorStore.dispatch({ type: TOGGLE_TERM, term: opt701 });
  assert.strictEqual(Boolean(xorStore.getState().terms.tagged[701]), true);
  xorStore.dispatch({ type: TOGGLE_EXCLUDE_TERM, term: opt702 });
  assert.strictEqual(Boolean(xorStore.getState().terms.tagged[701]), false, 'Исключение XOR-опции должно снимать положительный выбор соседа');
  assert.strictEqual(Boolean(xorStore.getState().terms.tagged.excluded[702]), true);

  const xorNegHtml = renderToStaticMarkup(
    React.createElement(TermsTreeItem, {
      term: xorLimb,
      details: {},
      tagged: xorStore.getState().terms.tagged,
      expanded: { 700: true },
      infoExpanded: {},
      realPotential: { has_metadata: false, rils: {}, pots: {} },
      filterQuery: '',
      actions: {},
    })
  );
  assert.match(
    xorNegHtml,
    /data-slug="article"[^>]*><div class="dm-facet-row is-xor-item is-descendant-included"/,
    'Неисключённая XOR-опция «Статья» должна подсвечиваться is-descendant-included при отрицании соседа'
  );
  assert.match(
    xorNegHtml,
    /data-slug="interview"[^>]*><div class="dm-facet-row is-xor-item is-descendant-included"/,
    'Неисключённая XOR-опция «Интервью» должна подсвечиваться is-descendant-included при отрицании соседа'
  );
  assert.match(
    xorNegHtml,
    /data-slug="analysis"[^>]*><div class="dm-facet-row is-xor-item is-excluded"/,
    'Исключённая XOR-опция «Разбор» должна помечаться is-excluded'
  );

  xorStore.dispatch({ type: TOGGLE_EXCLUDE_TERM, term: opt703 });
  assert.strictEqual(Boolean(xorStore.getState().terms.tagged.excluded[702]), true);
  assert.strictEqual(Boolean(xorStore.getState().terms.tagged.excluded[703]), true);
  // Selecting positive 701 again must clear both -702 and -703 exclusions and remove is-descendant-included.
  xorStore.dispatch({ type: TOGGLE_TERM, term: opt701 });
  assert.strictEqual(Boolean(xorStore.getState().terms.tagged[701]), true);
  assert.strictEqual(Boolean(xorStore.getState().terms.tagged.excluded[702]), false);
  assert.strictEqual(Boolean(xorStore.getState().terms.tagged.excluded[703]), false);
  const xorPosHtml = renderToStaticMarkup(
    React.createElement(TermsTreeItem, {
      term: xorLimb,
      details: {},
      tagged: xorStore.getState().terms.tagged,
      expanded: { 700: true },
      infoExpanded: {},
      realPotential: { has_metadata: false, rils: {}, pots: {} },
      filterQuery: '',
      actions: {},
    })
  );
  assert.doesNotMatch(xorPosHtml, /is-descendant-included/, 'При положительном выборе в XOR соседи не должны иметь is-descendant-included');

  // 13. Hierarchical OR 4-state semantics: selecting mid-node marks parent as is-ancestor-path,
  // mid-node as is-checked, mid-node children as is-descendant-included, and top-level siblings plain.
  const orStore = createStore(rootReducer);
  orStore.dispatch({
    type: LOAD_TERMS_TREE,
    json: [
      {
        id: 800,
        slug: 'hpo',
        name: 'Фенотипы HPO',
        semantic_rule: 10,
        structure: STRUCTURE_LIMB,
        specification_mode: 10,
        is_leaf: false,
        view_class: null,
        children: [
          {
            id: 810,
            slug: 'head-neck',
            name: 'Аномалия головы или шеи',
            semantic_rule: 10,
            structure: null,
            specification_mode: 10,
            is_leaf: false,
            view_class: null,
            children: [
              {
                id: 811,
                slug: 'head',
                name: 'Аномалия головы',
                semantic_rule: 10,
                structure: null,
                specification_mode: 10,
                is_leaf: false,
                view_class: null,
                children: [
                  { id: 8111, slug: 'wide-mouth', name: 'Широкий рот', semantic_rule: 10, structure: null, specification_mode: 10, is_leaf: true, view_class: null, children: [] },
                ],
              },
              { id: 812, slug: 'neck', name: 'Аномалия шеи', semantic_rule: 10, structure: null, specification_mode: 10, is_leaf: true, view_class: null, children: [] },
            ],
          },
          { id: 820, slug: 'eye', name: 'Аномалия глаза', semantic_rule: 10, structure: null, specification_mode: 10, is_leaf: true, view_class: null, children: [] },
        ],
      },
    ],
  });
  const orLimb = orStore.getState().terms.tree.root.children[0];
  const orUnfilteredHtml = renderToStaticMarkup(
    React.createElement(TermsTreeItem, {
      term: orLimb,
      details: {},
      tagged: orStore.getState().terms.tagged,
      expanded: { 800: true, 810: true, 811: true },
      infoExpanded: {},
      realPotential: { has_metadata: false, rils: {}, pots: {} },
      filterQuery: '',
      actions: {},
    })
  );
  assert.match(
    orUnfilteredHtml,
    /data-slug="head-neck"[^>]*><div class="dm-facet-row is-descendant-included"/,
    'До сужения OR-группы положительным выбором все доступные ветки участвуют в отборе (is-descendant-included)'
  );
  assert.match(
    orUnfilteredHtml,
    /data-slug="eye"[^>]*><div class="dm-facet-row is-descendant-included"/,
    'До сужения OR-группы положительным выбором все доступные ветки участвуют в отборе (is-descendant-included)'
  );

  const headNode = orLimb.children[0].children[0];
  orStore.dispatch({ type: TOGGLE_TERM, term: headNode });
  const orHtml = renderToStaticMarkup(
    React.createElement(TermsTreeItem, {
      term: orLimb,
      details: {},
      tagged: orStore.getState().terms.tagged,
      expanded: { 800: true, 810: true, 811: true },
      infoExpanded: {},
      realPotential: { has_metadata: false, rils: {}, pots: {} },
      filterQuery: '',
      actions: {},
    })
  );
  assert.match(orHtml, /data-slug="head-neck"[^>]*><div class="dm-facet-row is-ancestor-path"/, 'Предок выбранного OR-узла должен иметь is-ancestor-path');
  assert.match(orHtml, /data-slug="head"[^>]*><div class="dm-facet-row is-checked"/, 'Выбранный OR-узел должен иметь is-checked');
  assert.match(orHtml, /data-slug="wide-mouth"[^>]*><div class="dm-facet-row is-descendant-included"/, 'Потомок выбранного OR-узла должен иметь is-descendant-included');
  assert.match(orHtml, /data-slug="neck"[^>]*><div class="dm-facet-row"/, 'Невыбранный братский OR-узел не должен иметь is-descendant-included');
  assert.doesNotMatch(orHtml, /data-slug="neck"[^>]*><div class="dm-facet-row is-descendant-included"/);
  assert.doesNotMatch(orHtml, /data-slug="eye"[^>]*><div class="dm-facet-row is-descendant-included"/);

  // 14. Unified Tile & List ribbon anchor, [RUBRIC] + date ordering, emotional mark exclusion,
  // and List characteristic de-duplication (suppressing redundant Genre/Subject & redirect-url while keeping real chips).
  const editorialEntity = {
    ...state.entities.items.objects[0],
    id: 77701,
    entity_name: 'Цифровые итоги года',
    entity_model: 'publication',
    media: '<div class="ex-wrap-thumbnail"><a href="/territoriya/1.html"><img src="/media/1.jpg" alt=""/></a></div>',
    short_marks: [
      { name: 'Жанр', path: 'publication-genre', values: ['Лонгрид'], view_class: ['genre', 'longread'] },
      { name: 'Эмоция', path: 'emocionalnaya-okraska', values: ['Умничает'], view_class: ['hide-in-ribbon', 'emotion-nerd'] },
    ],
    short_characteristics: [
      { name: 'Перенаправление', path: 'entity/publication_wrapper/redirect-url', values: ['/territoriya/1.html'], view_class: ['hide-in-characteristics'] },
      { name: 'Жанр', path: 'publication-genre/zhanr', values: ['Лонгрид'], view_class: ['genre', 'longread'] },
      { name: 'Тематика', path: 'publication-subject', values: ['Территория'], view_class: [] },
    ],
    extra: {
      url: '/territoriya/1.html',
      published_date_display: '11 января 2022',
      short_subtitle: 'Новые сервисы для жителей региона.',
      rubrics: ['Белгородская область', 'Территория', 'Умничает'],
    },
  };
  const editorialTileHtml = renderWithStore(
    store,
    React.createElement(Tile, {
      items: [editorialEntity],
      actions: {},
      loading: false,
      descriptions: state.entities.descriptions,
      meta: state.entities.items.meta,
    })
  );
  const editorialListHtml = renderWithStore(
    store,
    React.createElement(List, {
      items: [editorialEntity],
      actions: {},
      loading: false,
      descriptions: { ...state.entities.descriptions, opened: { 77701: true } },
      meta: state.entities.items.meta,
    })
  );
  for (const [viewLabel, html] of [['Tile', editorialTileHtml], ['List', editorialListHtml]]) {
    assert.match(html, /<div class="ex-ribbon">Лонгрид<\/div>/, `${viewLabel} должен рендерить видимый риббон жанра`);
    assert.doesNotMatch(html, /Умничает/, `${viewLabel} не должен пропускать эмоциональные маркеры в бейджи рубрик или риббоны`);
    const rubricPos = html.indexOf('Белгородская область');
    const datePos = html.indexOf('11 января 2022');
    assert.ok(rubricPos > -1 && datePos > rubricPos, `${viewLabel} должен выводить метку рубрики перед датой публикации`);
  }
  assert.match(
    editorialListHtml,
    /<div class="wrap-list-item__image"><div class="ex-media">[\s\S]*?<ul class="ex-ribbons">/,
    'В режиме Список .ex-ribbons должен крепиться непосредственно к контейнеру миниатюры .wrap-list-item__image'
  );
  assert.doesNotMatch(
    editorialListHtml,
    /ex-attrs|ex-tags|Перенаправление/,
    'Режим Список должен подавлять дублирующие строки Жанр/Тематика и внутренний redirect-url'
  );

  return 'regressions';
}
