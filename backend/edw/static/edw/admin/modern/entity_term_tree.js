/* GoGen MDM Working Term Tree widget for Django Admin forms (0 external dependencies). */
(function () {
  'use strict';

  function safeParse(str, fallback) {
    try {
      const v = JSON.parse(str || '');
      return Array.isArray(v) ? v : fallback;
    } catch (_e) {
      return fallback;
    }
  }

  function initWorkingTermsWidget(widget) {
    const cfgEl = widget.querySelector('[data-role="config"]');
    const hiddenBox = widget.querySelector('[data-role="hidden-inputs"]');
    const treeContainer = widget.querySelector('[data-role="tree"]');
    const treeCounter = widget.querySelector('[data-role="counter"]');
    const treeSearch = widget.querySelector('[data-role="search"]');
    const btnExpandAll = widget.querySelector('[data-role="expand-all"]');
    const btnCollapseAll = widget.querySelector('[data-role="collapse-all"]');
    if (!cfgEl || !hiddenBox || !treeContainer) return;

    const fieldName = widget.dataset.fieldName || 'working_terms';
    const allowXorMulti = widget.dataset.allowXorMultiselect === '1';
    let cfg = {};
    try {
      cfg = JSON.parse(cfgEl.textContent || '{}');
    } catch (_e) {
      return;
    }

    const selectedTerms = new Set(safeParse(widget.dataset.selectedJson, []).map(Number).filter(n => n > 0));
    const parentRuleById = new Map();
    const checkboxById = new Map();
    const rowById = new Map();
    const childrenByParent = new Map();

    function indexNodes(nodes) {
      (nodes || []).forEach(function (n) {
        parentRuleById.set(n.id, n.rule);
        if (n.parent_id) {
          if (!childrenByParent.has(n.parent_id)) childrenByParent.set(n.parent_id, []);
          childrenByParent.get(n.parent_id).push(n.id);
        }
        if (n.children && n.children.length) indexNodes(n.children);
      });
    }
    indexNodes(cfg.working_term_tree || []);

    function hasCheckedDescendant(node) {
      if (selectedTerms.has(node.id)) return true;
      return Array.isArray(node.children) && node.children.some(hasCheckedDescendant);
    }

    function syncHiddenAndStates() {
      const arr = Array.from(selectedTerms).sort(function (a, b) { return a - b; });
      hiddenBox.replaceChildren();
      arr.forEach(function (tid) {
        const inp = document.createElement('input');
        inp.type = 'hidden';
        inp.name = fieldName;
        inp.value = String(tid);
        hiddenBox.appendChild(inp);
      });
      if (treeCounter) {
        treeCounter.textContent = 'Выбрано рабочих терминов: ' + arr.length;
      }
      rowById.forEach(function (row, id) {
        row.classList.toggle('is-checked', selectedTerms.has(id));
      });
      // Propagate indeterminate state on parent checkboxes
      const allLis = Array.from(treeContainer.querySelectorAll('li.edw-tree-item')).reverse();
      allLis.forEach(function (li) {
        const ownCb = li.querySelector(':scope > .edw-tree-row input[type="checkbox"]');
        const subUl = li.querySelector(':scope > ul.edw-tree-children');
        if (!ownCb || !subUl) return;
        if (ownCb.checked) {
          ownCb.indeterminate = false;
        } else {
          ownCb.indeterminate = Array.from(subUl.querySelectorAll('input[type="checkbox"]')).some(
            function (c) { return c.checked || c.indeterminate; }
          );
        }
      });
    }

    function buildTreeDom(nodes, depth) {
      const ul = document.createElement('ul');
      ul.className = depth > 0 ? 'edw-tree-children' : 'edw-tree-list';
      (nodes || []).forEach(function (node) {
        const li = document.createElement('li');
        li.className = 'edw-tree-item';
        li.dataset.name = (node.name + ' ' + (node.path || '') + ' ' + (node.slug || '')).toLowerCase();

        const row = document.createElement('div');
        row.className = 'edw-tree-row';
        rowById.set(node.id, row);

        const hasChildren = Array.isArray(node.children) && node.children.length > 0;
        const startOpen = depth < 1 || hasCheckedDescendant(node);
        let childUl = null;
        if (hasChildren) {
          const toggle = document.createElement('button');
          toggle.type = 'button';
          toggle.className = 'edw-tree-toggle';
          toggle.textContent = startOpen ? '▾' : '▸';
          toggle.title = 'Свернуть / развернуть ветку';
          toggle.addEventListener('click', function () {
            if (!childUl) return;
            const hidden = childUl.hidden;
            childUl.hidden = !hidden;
            toggle.textContent = hidden ? '▾' : '▸';
          });
          row.appendChild(toggle);
        } else {
          const sp = document.createElement('span');
          sp.className = 'edw-tree-spacer';
          row.appendChild(sp);
        }

        const lbl = document.createElement('label');
        lbl.className = 'edw-tree-label' + (node.selectable ? '' : ' edw-tree-header-label');
        if (node.path) {
          lbl.title = 'Путь: ' + node.path + ' (id=' + node.id + ')';
        }

        if (node.selectable) {
          const cb = document.createElement('input');
          cb.type = 'checkbox';
          cb.value = String(node.id);
          cb.checked = selectedTerms.has(node.id);
          checkboxById.set(node.id, cb);
          cb.addEventListener('change', function () {
            if (cb.checked) {
              selectedTerms.add(node.id);
              // Enforce XOR_RULE (20) on immediate parent unless routing-profile multiselect is enabled
              if (!allowXorMulti && node.parent_id && parentRuleById.get(node.parent_id) === 20) {
                (childrenByParent.get(node.parent_id) || []).forEach(function (sibId) {
                  if (sibId !== node.id && selectedTerms.has(sibId)) {
                    selectedTerms.delete(sibId);
                    const sibCb = checkboxById.get(sibId);
                    if (sibCb) sibCb.checked = false;
                  }
                });
              }
            } else {
              selectedTerms.delete(node.id);
            }
            syncHiddenAndStates();
          });
          lbl.appendChild(cb);
        }

        const titleSpan = document.createElement('span');
        titleSpan.className = 'edw-tree-title';
        titleSpan.textContent = node.name;
        lbl.appendChild(titleSpan);

        if (hasChildren && node.rule_label) {
          const rb = document.createElement('span');
          rb.className = 'edw-badge' + (node.rule === 20 ? ' edw-badge-xor' : '');
          rb.textContent = node.rule_label;
          if (allowXorMulti && node.rule === 20) {
            rb.title = 'Для профиля шаблона вёрстки разрешён выбор нескольких вариантов в этой ветви';
          }
          lbl.appendChild(rb);
        }
        (node.attr_badges || []).forEach(function (b) {
          const ab = document.createElement('span');
          ab.className = 'edw-badge';
          ab.textContent = b;
          lbl.appendChild(ab);
        });

        row.appendChild(lbl);
        li.appendChild(row);

        if (hasChildren) {
          childUl = buildTreeDom(node.children, depth + 1);
          childUl.hidden = !startOpen;
          li.appendChild(childUl);
        }
        ul.appendChild(li);
      });
      return ul;
    }

    treeContainer.replaceChildren();
    if ((cfg.working_term_tree || []).length) {
      treeContainer.appendChild(buildTreeDom(cfg.working_term_tree, 0));
    } else {
      const empty = document.createElement('p');
      empty.className = 'help';
      empty.textContent = 'Нет доступных рабочих терминов для ручной разметки.';
      treeContainer.appendChild(empty);
    }
    syncHiddenAndStates();

    function filterTree(q) {
      function visitLi(li) {
        const selfMatch = !q || (li.dataset.name || '').indexOf(q) !== -1;
        let childMatch = false;
        const childUl = li.querySelector(':scope > ul.edw-tree-children');
        const toggle = li.querySelector(':scope > .edw-tree-row > .edw-tree-toggle');
        if (childUl) {
          Array.from(childUl.children).forEach(function (c) {
            if (visitLi(c)) childMatch = true;
          });
          if (q && childMatch) {
            childUl.hidden = false;
            if (toggle) toggle.textContent = '▾';
          }
        }
        const visible = selfMatch || childMatch;
        li.hidden = !visible;
        return visible;
      }
      const rootUl = treeContainer.querySelector(':scope > ul.edw-tree-list');
      if (rootUl) {
        Array.from(rootUl.children).forEach(visitLi);
      }
    }

    if (treeSearch) {
      treeSearch.addEventListener('input', function () {
        filterTree(treeSearch.value.trim().toLowerCase());
      });
      treeSearch.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter') {
          ev.preventDefault();
          filterTree(treeSearch.value.trim().toLowerCase());
        } else if (ev.key === 'Escape' && treeSearch.value) {
          ev.preventDefault();
          treeSearch.value = '';
          filterTree('');
        }
      });
    }
    if (btnExpandAll) {
      btnExpandAll.addEventListener('click', function () {
        treeContainer.querySelectorAll('ul.edw-tree-children').forEach(function (u) { u.hidden = false; });
        treeContainer.querySelectorAll('.edw-tree-toggle').forEach(function (b) { b.textContent = '▾'; });
      });
    }
    if (btnCollapseAll) {
      btnCollapseAll.addEventListener('click', function () {
        treeContainer.querySelectorAll('ul.edw-tree-children').forEach(function (u) { u.hidden = true; });
        treeContainer.querySelectorAll('.edw-tree-toggle').forEach(function (b) { b.textContent = '▸'; });
      });
    }
  }

  function bootWorkingTermsWidgets() {
    document.querySelectorAll('.edw-working-terms-widget').forEach(initWorkingTermsWidget);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootWorkingTermsWidgets);
  } else {
    bootWorkingTermsWidgets();
  }
})();
