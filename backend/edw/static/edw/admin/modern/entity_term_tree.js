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

    // Native System-One (Laya S1) live autotagger toolbar button when EDW_AI['enabled'] is active
    // and no domain-specific block drafter (#edwpub-ai-form-meta) overrides it.
    const toolbar = widget.querySelector('.edw-tree-toolbar');
    if (
      widget.dataset.s1Enabled === '1' &&
      toolbar &&
      !document.getElementById('edwpub-ai-form-meta') &&
      widget.dataset.s1AutotagMounted !== '1'
    ) {
      widget.dataset.s1AutotagMounted = '1';
      const analyzeUrl = widget.dataset.s1AnalyzeUrl || '/edw/api/ai/analyze-draft/';
      const entityId = widget.dataset.entityId || '';

      const s1Btn = document.createElement('button');
      s1Btn.type = 'button';
      s1Btn.className = 'edw-btn-mini edw-s1-autotag-btn';
      s1Btn.textContent = '✨ Авторазметка ИИ (S1)';

      const undoBtn = document.createElement('button');
      undoBtn.type = 'button';
      undoBtn.className = 'edw-btn-mini';
      undoBtn.textContent = '↩ Отменить';
      undoBtn.hidden = true;

      const s1Status = document.createElement('span');
      s1Status.className = 'edw-s1-status';

      if (treeCounter) {
        toolbar.insertBefore(s1Btn, treeCounter);
        toolbar.insertBefore(undoBtn, treeCounter);
        toolbar.insertBefore(s1Status, treeCounter);
      } else {
        toolbar.appendChild(s1Btn);
        toolbar.appendChild(undoBtn);
        toolbar.appendChild(s1Status);
      }

      let prevCheckedSnapshot = null;

      function getCsrf() {
        const inp = document.querySelector('input[name="csrfmiddlewaretoken"]');
        if (inp && inp.value) return inp.value;
        const m = document.cookie.match(/(?:^|;\s*)[A-Za-z0-9_]*csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
      }

      function readFormField(names) {
        for (let i = 0; i < names.length; i += 1) {
          const el = document.getElementById('id_' + names[i]);
          if (el && typeof el.value === 'string' && el.value.trim()) {
            return el.value.trim();
          }
        }
        return '';
      }

      function expandAncestors(cb) {
        let cur = cb ? cb.closest('ul.edw-tree-children') : null;
        while (cur) {
          if (cur.hidden) {
            cur.hidden = false;
            const parentLi = cur.parentElement;
            const toggle = parentLi ? parentLi.querySelector(':scope > .edw-tree-row > .edw-tree-toggle') : null;
            if (toggle) toggle.textContent = '▾';
          }
          cur = cur.parentElement ? cur.parentElement.closest('ul.edw-tree-children') : null;
        }
      }

      function clearAiBadges() {
        treeContainer.querySelectorAll('.edw-s1-badge').forEach(function (b) { b.remove(); });
      }

      undoBtn.addEventListener('click', function () {
        if (!prevCheckedSnapshot) return;
        clearAiBadges();
        checkboxById.forEach(function (cb, tid) {
          const want = prevCheckedSnapshot.has(tid);
          if (cb.checked !== want) {
            cb.checked = want;
            cb.dispatchEvent(new Event('change', { bubbles: true }));
          }
        });
        undoBtn.hidden = true;
        s1Status.textContent = 'Авторазметка отменена.';
      });

      s1Btn.addEventListener('click', async function () {
        if (s1Btn.disabled) return;
        const payload = {
          entity_id: entityId || null,
          title: readFormField(['title', 'name', 'entity_name']),
          subtitle: readFormField(['subtitle', 'position_title', 'short_name', 'code']),
          lead: readFormField(['lead', 'headline', 'short_description', 'summary']),
          text: readFormField(['text', 'description', 'content', 'body', 'bio', 'notes']),
        };
        if (!payload.entity_id && !payload.title && !payload.lead && !payload.text) {
          s1Status.textContent = 'Сначала заполните название или описание объекта.';
          return;
        }
        prevCheckedSnapshot = new Set(selectedTerms);
        s1Btn.disabled = true;
        s1Btn.textContent = '⏳ Идёт S1-разметка…';
        s1Status.textContent = '';

        try {
          const resp = await fetch(analyzeUrl, {
            method: 'POST',
            credentials: 'same-origin',
            headers: {
              'X-CSRFToken': getCsrf(),
              'Content-Type': 'application/json',
              'Accept': 'application/json',
            },
            body: JSON.stringify(payload),
          });
          if (!resp.ok) throw new Error('HTTP ' + resp.status);
          const report = await resp.json();
          clearAiBadges();
          if (treeSearch && treeSearch.value) {
            treeSearch.value = '';
            filterTree('');
          }
          const accepted = (report.terms || []).filter(function (t) { return t && t.accepted; }).slice().reverse();
          let added = 0;
          accepted.forEach(function (t) {
            const tid = Number(t.term_id);
            const cb = checkboxById.get(tid);
            if (!cb) return;
            const wasChecked = prevCheckedSnapshot.has(tid);
            expandAncestors(cb);
            if (!cb.checked) {
              cb.checked = true;
              cb.dispatchEvent(new Event('change', { bubbles: true }));
            }
            if (cb.checked) {
              if (!wasChecked) added += 1;
              const lbl = cb.closest('.edw-tree-label');
              if (lbl) {
                const b = document.createElement('span');
                b.className = 'edw-badge edw-s1-badge';
                b.textContent = (wasChecked ? '✓ S1 ' : '✨ S1 ') + Math.round((Number(t.confidence) || 0) * 100) + '%';
                lbl.appendChild(b);
              }
            }
          });
          undoBtn.hidden = false;
          s1Status.textContent =
            (added > 0 ? ('+' + added + ' термин(ов)') : 'Новых отметок нет') +
            ' · ' + (report.backend || 's1') +
            (report.latency_ms != null ? (' · ' + Math.round(report.latency_ms) + ' мс') : '');
        } catch (err) {
          s1Status.textContent = 'Ошибка S1: ' + (err && err.message ? err.message : err);
        } finally {
          s1Btn.disabled = false;
          s1Btn.textContent = '✨ Авторазметка ИИ (S1)';
        }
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
