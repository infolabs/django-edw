/*
 * Smoke-тест дерева терминов (фасеты): TermsTree + TermsTreeItem +
 * TermsTreeItemInfo на состоянии из реального редьюсера terms.
 */
import assert from 'node:assert/strict';

import React from 'react';

import ActiveFilterChips from 'components/ActiveFilterChips';
import TermsTree from 'components/TermsTree';
import Actions from 'actions';

import {ENTRY_POINT_ID, TERM_NAMES, entryPoints} from './fixtures';
import {createEdwStore, renderWithStore} from './harness';


export default function termsTreeTest() {
  const store = createEdwStore();

  const markup = renderWithStore(store, React.createElement(TermsTree, {
    entry_points: entryPoints,
    entry_point_id: ENTRY_POINT_ID,
  }));

  assert.match(markup, /class="terms-tree"/, 'дерево терминов не отрисовалось');
  assert.ok(
    markup.includes(TERM_NAMES.it),
    'видимый узел дерева терминов отсутствует в разметке'
  );
  assert.ok(
    markup.includes(TERM_NAMES.software),
    'дочерний термин с семантическим правилом OR не отрисовался'
  );
  assert.match(
    markup,
    /class="ex-icon-info"/,
    'иконка информации о термине не отрисовалась'
  );
  assert.match(
    markup,
    /data-slug="it"/,
    'узел дерева потерял data-slug термина'
  );
  assert.match(
    markup,
    /class="dm-sidebar"/,
    'рубрикатор GoGen (.dm-sidebar) не отрисовался'
  );
  assert.match(
    markup,
    /class="dm-facet-search"/,
    'поле быстрого поиска по рубрикам (.dm-facet-search) отсутствует'
  );
  assert.match(
    markup,
    /dm-facet-excl-btn/,
    'кнопка исключения рубрики (−) отсутствует'
  );

  // Проверка: базовые пины витрины не должны отображаться в ActiveFilterChips до действий пользователя,
  // а все новые экшены должны быть экспортированы из actions/index.js
  assert.equal(typeof Actions.toggleExcludeTerm, 'function', 'Actions.toggleExcludeTerm не экспортирован');
  assert.equal(typeof Actions.toggleExpandTerm, 'function', 'Actions.toggleExpandTerm не экспортирован');
  assert.equal(typeof Actions.resetAllTerms, 'function', 'Actions.resetAllTerms не экспортирован');
  assert.equal(typeof Actions.setTreeFilterQuery, 'function', 'Actions.setTreeFilterQuery не экспортирован');
  const initialChipsMarkup = renderWithStore(store, React.createElement(ActiveFilterChips));
  assert.equal(initialChipsMarkup, '', 'до выбора пользователем чипы базовых пинов витрины должны отсутствовать');

  // Проверка исключения термина (NOT / -id) и панели активных чипов (.dm-active-bar)
  const swNode = Object.values(store.getState().terms.tree.hash).find((n) => n.name === TERM_NAMES.software);
  assert.ok(swNode, 'узел software не найден в tree.hash');
  Actions.toggleExcludeTerm(swNode)(store.dispatch);
  assert.ok(
    store.getState().terms.tagged.items.includes(-swNode.id),
    'исключённый термин должен попадать в tagged.items со знаком минус'
  );
  const chipsMarkup = renderWithStore(store, React.createElement(ActiveFilterChips));
  assert.match(chipsMarkup, /dm-active-bar/, 'панель активных фильтров (.dm-active-bar) не отрисовалась');
  assert.match(chipsMarkup, /is-excluded/, 'чип исключённого термина не помечен is-excluded');

  return 'terms tree';
}
