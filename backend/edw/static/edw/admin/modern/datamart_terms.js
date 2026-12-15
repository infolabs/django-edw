/* Autonomous Jinn/django-edw TermTreeWidget (node_template='extended') for DataMartAdmin (0 external deps). */
(() => {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const FLAGS_SPEC = [
    { key: 'active', title: 'Активность', test: n => Boolean(n.active) },
    { key: 'characteristic', title: 'Характеристика', test: n => Boolean((n.attributes || 0) & 1) },
    { key: 'mark', title: 'Метка', test: n => Boolean((n.attributes || 0) & 2) },
    { key: 'relation', title: 'Отношение', test: n => Boolean((n.attributes || 0) & 4) },
  ];

  function initWidget(widget) {
    const fieldName = widget.dataset.fieldName || 'term_ids';
    const treeUrl = widget.dataset.treeUrl || '';
    const indicatorsUrl = widget.dataset.indicatorsUrl || '';
    const hiddenBox = widget.querySelector('[data-role="hidden-inputs"]');
    const treeRoot = widget.querySelector('[data-role="tree-root"]');
    const searchInput = widget.querySelector('[data-role="search"]');
    const searchResults = widget.querySelector('[data-role="search-results"]');
    const chipsBox = widget.querySelector('[data-role="chips"]');
    const countEl = widget.querySelector('[data-role="count"]');
    const clearBtn = widget.querySelector('[data-role="clear"]');
    if (!hiddenBox || !treeRoot || !searchResults || !treeUrl) return;

    // Authoritative map of selected/excluded terms: id (>0) -> { id, excluded, label, path }
    const selectedMap = new Map();
    try {
      const initialItems = JSON.parse(widget.dataset.initialItems || '[]');
      for (const item of initialItems) {
        const rawSigned = Number(item.signed_id !== undefined ? item.signed_id : item.id);
        const id = Math.abs(rawSigned);
        if (Number.isSafeInteger(id) && id > 0) {
          selectedMap.set(id, {
            id,
            excluded: Boolean(item.excluded || rawSigned < 0),
            label: String(item.label || `#${id}`),
            path: String(item.path || ''),
          });
        }
      }
    } catch (_err) {
      for (const inp of hiddenBox.querySelectorAll('input[type="hidden"]')) {
        const rawSigned = Number(inp.value);
        const id = Math.abs(rawSigned);
        if (Number.isSafeInteger(id) && id > 0) {
          selectedMap.set(id, { id, excluded: rawSigned < 0, label: `#${id}`, path: '' });
        }
      }
    }

    let searchTimer = null;
    let searchAbort = null;
    let lpTimer = null;
    let lpStart = null;
    let suppressClickUntil = 0;

    function buildUrl(params) {
      const u = new URL(treeUrl, window.location.origin);
      for (const [k, v] of Object.entries(params)) {
        if (v !== undefined && v !== null && v !== '') {
          u.searchParams.set(k, String(v));
        }
      }
      return u.pathname + u.search;
    }

    function toggleNodeExclude(node) {
      const existing = selectedMap.get(node.id);
      if (existing && existing.excluded) {
        selectedMap.delete(node.id);
      } else {
        selectedMap.set(node.id, {
          id: node.id,
          excluded: true,
          label: node.name || (existing && existing.label) || `#${node.id}`,
          path: node.path || (existing && existing.path) || '',
        });
      }
      syncAll();
    }

    function syncAll() {
      // 1. Sync authoritative hidden <input name="term_ids" value="..."> elements (signed: <0 for NOT)
      hiddenBox.replaceChildren();
      for (const item of selectedMap.values()) {
        const inp = document.createElement('input');
        inp.type = 'hidden';
        inp.name = fieldName;
        inp.value = String(item.excluded ? -item.id : item.id);
        hiddenBox.appendChild(inp);
      }

      // 2. Sync count, clear button & selected chips bar
      if (countEl) countEl.textContent = `Выбрано: ${selectedMap.size}`;
      if (clearBtn) clearBtn.hidden = selectedMap.size === 0;
      if (chipsBox) {
        chipsBox.replaceChildren();
        chipsBox.hidden = selectedMap.size === 0;
        for (const item of selectedMap.values()) {
          const chip = document.createElement('span');
          chip.className = 'dm-term-chip' + (item.excluded ? ' is-excluded' : '');
          chip.dataset.termId = String(item.id);
          if (item.path) chip.title = item.path;

          const pol = document.createElement('button');
          pol.type = 'button';
          pol.className = 'dm-term-chip-polarity ' + (item.excluded ? 'is-exclude' : 'is-include');
          pol.textContent = item.excluded ? '−' : '✓';
          pol.title = item.excluded
            ? 'Исключено — нажмите, чтобы включить (✓)'
            : 'Включено — нажмите, чтобы исключить (−)';
          pol.setAttribute('aria-label', `Инвертировать ${item.label}`);
          pol.addEventListener('click', () => {
            item.excluded = !item.excluded;
            syncAll();
          });
          chip.appendChild(pol);

          const txt = document.createElement('span');
          txt.className = 'dm-term-chip-text';
          txt.textContent = item.label;
          chip.appendChild(txt);

          const rm = document.createElement('button');
          rm.type = 'button';
          rm.className = 'dm-term-chip-rm';
          rm.textContent = '×';
          rm.setAttribute('aria-label', `Убрать ${item.label}`);
          rm.addEventListener('click', () => {
            selectedMap.delete(item.id);
            syncAll();
          });
          chip.appendChild(rm);
          chipsBox.appendChild(chip);
        }
      }

      // 3. Sync visible checkboxes in tree & search results
      for (const cb of widget.querySelectorAll('input.dm-term-cb')) {
        const id = Number(cb.value);
        const entry = selectedMap.get(id);
        const isChecked = Boolean(entry && !entry.excluded);
        const isExcluded = Boolean(entry && entry.excluded);
        cb.checked = isChecked;
        const row = cb.closest('.dm-tree-row');
        if (row) {
          row.classList.toggle('is-checked', isChecked);
          row.classList.toggle('is-excluded', isExcluded);
        }
      }

      // 4. Propagate indeterminate indicator up folder hierarchy
      const folders = [...treeRoot.querySelectorAll('li.dm-tree-node')].reverse();
      for (const li of folders) {
        const ownCb = li.querySelector(':scope > .dm-tree-row input.dm-term-cb');
        const ownRow = li.querySelector(':scope > .dm-tree-row');
        const subBox = li.querySelector(':scope > .dm-tree-children');
        if (!ownCb || !subBox) continue;
        if (ownCb.checked || (ownRow && ownRow.classList.contains('is-excluded'))) {
          ownCb.indeterminate = false;
        } else {
          const hasDesc = [...subBox.querySelectorAll('input.dm-term-cb')]
            .some(c => c.checked || c.indeterminate || c.closest('.dm-tree-row')?.classList.contains('is-excluded'));
          ownCb.indeterminate = hasDesc;
        }
      }
    }

    function createFlagsBar(node) {
      const wrap = document.createElement('span');
      wrap.className = 'dm-term-flags';
      for (const spec of FLAGS_SPEC) {
        const on = spec.test(node);
        const span = document.createElement('span');
        span.className = 'dm-flag';
        span.dataset.on = on ? '1' : '0';
        span.title = `${spec.title}: ${on ? 'да' : 'нет'}`;

        if (indicatorsUrl) {
          const svg = document.createElementNS(SVG_NS, 'svg');
          svg.setAttribute('width', '14');
          svg.setAttribute('height', '14');
          svg.setAttribute('aria-hidden', 'true');
          const use = document.createElementNS(SVG_NS, 'use');
          use.setAttribute('href', `${indicatorsUrl}#${spec.key}`);
          svg.appendChild(use);
          span.appendChild(svg);
        }
        wrap.appendChild(span);
      }
      return wrap;
    }

    function createNodeLi(node, { showPathHint = false, idPrefix = 'dm-cb-' } = {}) {
      // Backfill label/path in selectedMap if node was initially known by ID
      if (selectedMap.has(node.id)) {
        const prev = selectedMap.get(node.id);
        selectedMap.set(node.id, {
          id: node.id,
          excluded: Boolean(prev && prev.excluded),
          label: node.name,
          path: node.path || '',
        });
      }

      const li = document.createElement('li');
      li.className = 'dm-tree-node';
      li.dataset.termId = String(node.id);
      li.setAttribute('role', 'treeitem');

      const curEntry = selectedMap.get(node.id);
      const row = document.createElement('div');
      row.className = 'dm-tree-row';
      if (curEntry && !curEntry.excluded) row.classList.add('is-checked');
      if (curEntry && curEntry.excluded) row.classList.add('is-excluded');

      const left = document.createElement('div');
      left.className = 'dm-tree-left';

      let toggler = null;
      if (node.has_children && !showPathHint) {
        const badge = document.createElement('span');
        badge.className = 'dm-rule-badge';
        badge.title = `Семантическое правило: ${node.rule_label}`;
        if (node.icon) {
          const img = document.createElement('img');
          img.src = node.icon;
          img.alt = `Семантическое правило: ${node.rule_label}`;
          img.width = 14;
          img.height = 14;
          badge.appendChild(img);
        }
        if (node.overlay) {
          const ov = document.createElement('img');
          ov.className = 'dm-rule-overlay';
          ov.src = node.overlay;
          ov.alt = '';
          ov.width = 14;
          ov.height = 14;
          badge.appendChild(ov);
        }
        left.appendChild(badge);

        toggler = document.createElement('button');
        toggler.type = 'button';
        toggler.className = 'dm-toggler';
        const isOpen = Boolean(node.expanded && Array.isArray(node.children));
        toggler.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
        toggler.setAttribute('aria-label', `${isOpen ? 'Свернуть' : 'Развернуть'} ${node.name}`);
        toggler.textContent = isOpen ? '▼' : '▶';
        left.appendChild(toggler);
      } else {
        const spacer = document.createElement('span');
        spacer.className = 'dm-leaf-spacer';
        spacer.setAttribute('aria-hidden', 'true');
        left.appendChild(spacer);
      }

      const cbId = `${idPrefix}${fieldName}-${node.id}`;
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.className = 'dm-term-cb';
      cb.id = cbId;
      cb.value = String(node.id);
      cb.checked = Boolean(curEntry && !curEntry.excluded);
      cb.addEventListener('click', e => {
        if (Date.now() < suppressClickUntil) {
          e.preventDefault();
          return;
        }
        if (e.altKey) {
          e.preventDefault();
          toggleNodeExclude(node);
          return;
        }
        const entry = selectedMap.get(node.id);
        if (entry && entry.excluded) {
          e.preventDefault();
          selectedMap.delete(node.id);
          syncAll();
        }
      });
      cb.addEventListener('change', () => {
        const entry = selectedMap.get(node.id);
        if (entry && entry.excluded) {
          selectedMap.delete(node.id);
        } else if (cb.checked) {
          selectedMap.set(node.id, { id: node.id, excluded: false, label: node.name, path: node.path || '' });
        } else {
          selectedMap.delete(node.id);
        }
        syncAll();
      });
      left.appendChild(cb);

      const lbl = document.createElement('label');
      lbl.className = 'dm-term-label';
      lbl.htmlFor = cbId;
      lbl.title = `Термин id:${node.id}. Путь: ${node.path}. Семантическое правило: ${node.rule_label} (Alt + клик — исключить)`;
      lbl.textContent = node.name;
      lbl.addEventListener('click', e => {
        if (Date.now() < suppressClickUntil) {
          e.preventDefault();
          return;
        }
        if (e.altKey) {
          e.preventDefault();
          toggleNodeExclude(node);
          return;
        }
        const entry = selectedMap.get(node.id);
        if (entry && entry.excluded) {
          e.preventDefault();
          selectedMap.delete(node.id);
          syncAll();
        }
      });

      if (showPathHint && node.path && node.path !== node.name) {
        const hint = document.createElement('span');
        hint.className = 'dm-term-path-hint';
        hint.textContent = `(${node.path})`;
        lbl.appendChild(hint);
      }
      left.appendChild(lbl);

      const rightBox = document.createElement('div');
      rightBox.className = 'dm-tree-right';

      const exclBtn = document.createElement('button');
      exclBtn.type = 'button';
      exclBtn.className = 'dm-tree-excl-btn';
      exclBtn.textContent = '−';
      exclBtn.title = 'Исключить из витрины (Alt + клик)';
      exclBtn.setAttribute('aria-label', `Исключить ${node.name}`);
      exclBtn.addEventListener('click', e => {
        e.preventDefault();
        e.stopPropagation();
        toggleNodeExclude(node);
      });
      rightBox.appendChild(exclBtn);
      rightBox.appendChild(createFlagsBar(node));

      row.addEventListener('pointerdown', e => {
        if (e.pointerType !== 'touch' && e.pointerType !== 'pen') return;
        if (e.target.closest('.dm-toggler, .dm-tree-excl-btn')) return;
        if (lpTimer) clearTimeout(lpTimer);
        lpStart = { x: e.clientX || 0, y: e.clientY || 0 };
        lpTimer = setTimeout(() => {
          lpTimer = null;
          lpStart = null;
          suppressClickUntil = Date.now() + 650;
          toggleNodeExclude(node);
        }, 400);
      });
      row.addEventListener('pointermove', e => {
        if (!lpTimer || !lpStart) return;
        const dx = (e.clientX || 0) - lpStart.x;
        const dy = (e.clientY || 0) - lpStart.y;
        if (dx * dx + dy * dy > 64) {
          clearTimeout(lpTimer);
          lpTimer = null;
          lpStart = null;
        }
      }, { passive: true });
      row.addEventListener('pointerup', () => { if (lpTimer) { clearTimeout(lpTimer); lpTimer = null; } }, { passive: true });
      row.addEventListener('pointercancel', () => { if (lpTimer) { clearTimeout(lpTimer); lpTimer = null; } }, { passive: true });

      row.appendChild(left);
      row.appendChild(rightBox);
      li.appendChild(row);

      if (node.has_children && !showPathHint) {
        const childrenBox = document.createElement('div');
        childrenBox.className = 'dm-tree-children';
        if (node.expanded && Array.isArray(node.children)) {
          childrenBox.hidden = false;
          childrenBox.dataset.loaded = '1';
          childrenBox.appendChild(renderNodeList(node.children));
        } else {
          childrenBox.hidden = true;
          childrenBox.dataset.loaded = '0';
        }
        li.appendChild(childrenBox);

        toggler.addEventListener('click', () => {
          toggleFolder(node, toggler, childrenBox);
        });
      }

      return li;
    }

    function renderNodeList(nodes, opts = {}) {
      const ul = document.createElement('ul');
      ul.className = 'dm-tree-list';
      ul.setAttribute('role', 'group');
      for (const n of nodes) {
        ul.appendChild(createNodeLi(n, opts));
      }
      return ul;
    }

    async function toggleFolder(node, toggler, childrenBox) {
      const expanded = toggler.getAttribute('aria-expanded') === 'true';
      if (expanded) {
        toggler.setAttribute('aria-expanded', 'false');
        toggler.setAttribute('aria-label', `Развернуть ${node.name}`);
        toggler.textContent = '▶';
        childrenBox.hidden = true;
        return;
      }

      toggler.setAttribute('aria-expanded', 'true');
      toggler.setAttribute('aria-label', `Свернуть ${node.name}`);
      toggler.textContent = '▼';
      childrenBox.hidden = false;

      if (childrenBox.dataset.loaded === '1') {
        syncAll();
        return;
      }

      childrenBox.replaceChildren();
      const loading = document.createElement('div');
      loading.className = 'dm-terms-loading';
      loading.textContent = 'Загрузка…';
      childrenBox.appendChild(loading);

      try {
        const res = await fetch(buildUrl({ node: node.id }), {
          credentials: 'same-origin',
          headers: { Accept: 'application/json' },
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        childrenBox.replaceChildren();
        const kids = Array.isArray(data.children) ? data.children : [];
        if (kids.length === 0) {
          const empty = document.createElement('div');
          empty.className = 'dm-terms-empty';
          empty.textContent = 'Нет подчинённых терминов';
          childrenBox.appendChild(empty);
        } else {
          childrenBox.appendChild(renderNodeList(kids));
        }
        childrenBox.dataset.loaded = '1';
        syncAll();
      } catch (_err) {
        childrenBox.replaceChildren();
        const err = document.createElement('div');
        err.className = 'dm-terms-empty';
        err.textContent = 'Не удалось загрузить ветвь';
        childrenBox.appendChild(err);
      }
    }

    async function loadInitialTree() {
      const selectedCsv = [...selectedMap.values()]
        .map(it => (it.excluded ? -it.id : it.id))
        .join(',');
      try {
        const res = await fetch(buildUrl({ selected: selectedCsv, open_selected: '1' }), {
          credentials: 'same-origin',
          headers: { Accept: 'application/json' },
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        treeRoot.replaceChildren();
        const roots = Array.isArray(data.nodes) ? data.nodes : [];
        if (roots.length === 0) {
          const empty = document.createElement('div');
          empty.className = 'dm-terms-empty';
          empty.textContent = 'Нет доступных терминов';
          treeRoot.appendChild(empty);
        } else {
          treeRoot.appendChild(renderNodeList(roots));
        }
        syncAll();
      } catch (_err) {
        treeRoot.replaceChildren();
        const err = document.createElement('div');
        err.className = 'dm-terms-empty';
        err.textContent = 'Ошибка загрузки дерева терминов';
        treeRoot.appendChild(err);
      }
    }

    async function runSearch(query) {
      if (searchAbort) searchAbort.abort();
      const q = query.trim();
      if (!q) {
        searchResults.hidden = true;
        searchResults.replaceChildren();
        treeRoot.hidden = false;
        syncAll();
        return;
      }

      treeRoot.hidden = true;
      searchResults.hidden = false;
      searchResults.replaceChildren();
      const loading = document.createElement('div');
      loading.className = 'dm-terms-loading';
      loading.textContent = 'Поиск…';
      searchResults.appendChild(loading);

      const ctrl = new AbortController();
      searchAbort = ctrl;
      try {
        const res = await fetch(buildUrl({ q }), {
          credentials: 'same-origin',
          headers: { Accept: 'application/json' },
          signal: ctrl.signal,
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (ctrl.signal.aborted) return;
        searchResults.replaceChildren();
        const items = Array.isArray(data.results) ? data.results : [];
        if (items.length === 0) {
          const empty = document.createElement('div');
          empty.className = 'dm-terms-empty';
          empty.textContent = 'Совпадений не найдено';
          searchResults.appendChild(empty);
        } else {
          searchResults.appendChild(renderNodeList(items, { showPathHint: true, idPrefix: 'dm-search-cb-' }));
          syncAll();
        }
      } catch (err) {
        if (err && err.name === 'AbortError') return;
        searchResults.replaceChildren();
        const msg = document.createElement('div');
        msg.className = 'dm-terms-empty';
        msg.textContent = 'Ошибка поиска терминов';
        searchResults.appendChild(msg);
      }
    }

    if (searchInput) {
      searchInput.addEventListener('input', () => {
        if (searchTimer) clearTimeout(searchTimer);
        searchTimer = setTimeout(() => runSearch(searchInput.value), 180);
      });
      searchInput.addEventListener('keydown', e => {
        if (e.key === 'Enter') {
          e.preventDefault();
          if (searchTimer) clearTimeout(searchTimer);
          runSearch(searchInput.value);
        } else if (e.key === 'Escape' && searchInput.value) {
          e.preventDefault();
          searchInput.value = '';
          runSearch('');
        }
      });
    }

    if (clearBtn) {
      clearBtn.addEventListener('click', () => {
        selectedMap.clear();
        syncAll();
      });
    }

    loadInitialTree();
  }

  /* ==========================================================================
   * Jinn / django-edw TabularInlines:
   * 1) РАЗРЕШЕНИЯ ВИТРИН ДАННЫХ (DataMartPermission)
   * 2) ОТНОШЕНИЯ (DataMartRelation with multi-Entity subject picker)
   * ========================================================================== */
  function parseJsonAttr(el, attr, fallback) {
    try {
      const raw = el?.dataset?.[attr];
      return raw ? JSON.parse(raw) : fallback;
    } catch (_err) {
      return fallback;
    }
  }

  function attachLiveLookup({ input, dropdown, fetchItems, onSelect }) {
    let timer = null;
    let abortCtrl = null;

    function hide() {
      dropdown.hidden = true;
      dropdown.replaceChildren();
    }

    async function queryNow() {
      if (abortCtrl) abortCtrl.abort();
      abortCtrl = new AbortController();
      const q = input.value.trim();
      try {
        const items = await fetchItems(q, abortCtrl.signal);
        dropdown.replaceChildren();
        if (!items.length) {
          const empty = document.createElement('div');
          empty.className = 'dm-terms-empty';
          empty.textContent = 'Ничего не найдено';
          dropdown.appendChild(empty);
        } else {
          for (const item of items) {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'dm-picker-option';
            const left = document.createElement('span');
            left.textContent = item.label || `#${item.id}`;
            const right = document.createElement('span');
            right.className = 'dm-picker-option-meta';
            right.textContent = item.type_label ? `${item.type_label} #${item.id}` : `#${item.id}`;
            btn.appendChild(left);
            btn.appendChild(right);
            btn.addEventListener('mousedown', ev => {
              ev.preventDefault();
              onSelect(item);
              input.value = '';
              hide();
            });
            dropdown.appendChild(btn);
          }
        }
        dropdown.hidden = false;
      } catch (err) {
        if (err && err.name === 'AbortError') return;
        hide();
      }
    }

    input.addEventListener('focus', () => {
      queryNow();
    });
    input.addEventListener('input', () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(queryNow, 160);
    });
    input.addEventListener('keydown', ev => {
      if (ev.key === 'Escape') {
        hide();
      } else if (ev.key === 'Enter') {
        ev.preventDefault();
        queryNow();
      }
    });
    input.addEventListener('blur', () => {
      setTimeout(hide, 150);
    });

    return { refresh: queryNow, hide };
  }

  function initPermissionsInline() {
    const section = document.getElementById('dm-permissions-inline');
    const hiddenInput = document.querySelector('input[name="permissions_json"]');
    if (!section || !hiddenInput) return;

    const lookupUrl = section.dataset.lookupUrl || '';
    const tbody = section.querySelector('[data-role="perm-rows"]');
    const addBtn = section.querySelector('[data-role="add-perm"]');
    const initialRows = parseJsonAttr(section, 'initial', []);
    const rowsState = [];

    function syncHidden() {
      const payload = [];
      for (const st of rowsState) {
        if (st.user && st.user.id) {
          payload.push({
            user_id: Number(st.user.id),
            can_add: Boolean(st.canAdd),
            can_change: Boolean(st.canChange),
            can_delete: Boolean(st.canDelete),
          });
        }
      }
      hiddenInput.value = JSON.stringify(payload);
    }

    function addRow(init = {}) {
      const state = {
        user: init.user && init.user.id ? init.user : null,
        canAdd: init.can_add !== undefined ? Boolean(init.can_add) : true,
        canChange: init.can_change !== undefined ? Boolean(init.can_change) : true,
        canDelete: init.can_delete !== undefined ? Boolean(init.can_delete) : true,
      };
      rowsState.push(state);

      const tr = document.createElement('tr');
      tr.className = 'dm-perm-row';

      // 1. User picker cell
      const tdUser = document.createElement('td');
      const wrap = document.createElement('div');
      wrap.className = 'dm-picker-wrap';
      const chips = document.createElement('div');
      chips.className = 'dm-picker-chips';
      const controls = document.createElement('div');
      controls.className = 'dm-picker-controls';
      const searchInp = document.createElement('input');
      searchInp.type = 'search';
      searchInp.className = 'dm-picker-input';
      searchInp.placeholder = '🔍 Найти пользователя по логину, ФИО или #ID…';
      searchInp.autocomplete = 'off';
      controls.appendChild(searchInp);
      const dropdown = document.createElement('div');
      dropdown.className = 'dm-picker-dropdown';
      dropdown.hidden = true;

      function renderUserChip() {
        chips.replaceChildren();
        if (state.user && state.user.id) {
          const chip = document.createElement('span');
          chip.className = 'dm-term-chip';
          const txt = document.createElement('span');
          txt.textContent = state.user.label || `${state.user.username || 'user'} (#${state.user.id})`;
          const rm = document.createElement('button');
          rm.type = 'button';
          rm.className = 'dm-term-chip-rm';
          rm.textContent = '×';
          rm.title = 'Сменить пользователя';
          rm.addEventListener('click', () => {
            state.user = null;
            renderUserChip();
            syncHidden();
            searchInp.focus();
          });
          chip.appendChild(txt);
          chip.appendChild(rm);
          chips.appendChild(chip);
          controls.hidden = true;
        } else {
          controls.hidden = false;
        }
      }

      attachLiveLookup({
        input: searchInp,
        dropdown,
        fetchItems: async (q, signal) => {
          const u = new URL(lookupUrl, window.location.origin);
          if (q) u.searchParams.set('q', q);
          const r = await fetch(u.pathname + u.search, { credentials: 'same-origin', signal });
          if (!r.ok) return [];
          const data = await r.json();
          const taken = new Set(rowsState.map(x => x.user?.id).filter(Boolean));
          return (data.results || []).filter(item => !taken.has(item.id));
        },
        onSelect: item => {
          state.user = item;
          renderUserChip();
          syncHidden();
        },
      });

      renderUserChip();
      wrap.appendChild(chips);
      wrap.appendChild(controls);
      wrap.appendChild(dropdown);
      tdUser.appendChild(wrap);
      tr.appendChild(tdUser);

      // 2-4. Checkboxes: can_add, can_change, can_delete
      for (const [prop, label] of [
        ['canAdd', 'Может добавлять'],
        ['canChange', 'Может изменять'],
        ['canDelete', 'Может удалять'],
      ]) {
        const td = document.createElement('td');
        td.className = 'dm-col-center';
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = state[prop];
        cb.setAttribute('aria-label', label);
        cb.addEventListener('change', () => {
          state[prop] = cb.checked;
          syncHidden();
        });
        td.appendChild(cb);
        tr.appendChild(td);
      }

      // 5. Remove button
      const tdRm = document.createElement('td');
      tdRm.className = 'dm-col-center';
      const rmBtn = document.createElement('button');
      rmBtn.type = 'button';
      rmBtn.className = 'dm-row-remove-btn';
      rmBtn.textContent = '×';
      rmBtn.title = 'Удалить строку разрешения';
      rmBtn.addEventListener('click', () => {
        const idx = rowsState.indexOf(state);
        if (idx !== -1) rowsState.splice(idx, 1);
        tr.remove();
        syncHidden();
      });
      tdRm.appendChild(rmBtn);
      tr.appendChild(tdRm);

      tbody.appendChild(tr);
      syncHidden();
    }

    if (Array.isArray(initialRows) && initialRows.length > 0) {
      for (const r of initialRows) addRow(r);
    } else {
      addRow();
    }

    addBtn?.addEventListener('click', () => addRow());
    document.getElementById('datamart-admin-form')?.addEventListener('submit', syncHidden);
  }

  function initRelationsInline() {
    const section = document.getElementById('dm-relations-inline');
    const hiddenInput = document.querySelector('input[name="relations_json"]');
    if (!section || !hiddenInput) return;

    const lookupUrl = section.dataset.lookupUrl || '';
    const relTerms = parseJsonAttr(section, 'relationTerms', []);
    const directions = parseJsonAttr(section, 'directions', [
      { value: 'b', label: 'Двунаправленная' },
      { value: 'f', label: 'Прямая (объект → субъект)' },
      { value: 'r', label: 'Обратная (субъект → объект)' },
    ]);
    const initialRows = parseJsonAttr(section, 'initial', []);
    const tbody = section.querySelector('[data-role="rel-rows"]');
    const addBtn = section.querySelector('[data-role="add-rel"]');
    const rowsState = [];

    const KIND_FILTERS = [
      { value: '', label: 'Все типы' },
      { value: 'doctor', label: 'Врач' },
      { value: 'disease', label: 'Заболевание' },
      { value: 'patient', label: 'Пациент' },
      { value: 'clinicalcase', label: 'Клин. случай' },
      { value: 'medicalconcept', label: 'Понятие HPO' },
    ];

    function syncHidden() {
      const payload = [];
      for (const st of rowsState) {
        const hasTerm = st.termId !== '' && st.termId !== null && st.termId !== undefined;
        const subjIds = [...st.subjects.keys()];
        if (hasTerm || subjIds.length > 0) {
          payload.push({
            term_id: hasTerm ? Number(st.termId) : null,
            direction: st.direction || 'b',
            subject_ids: subjIds,
          });
        }
      }
      hiddenInput.value = JSON.stringify(payload);
    }

    function addRow(init = {}) {
      const subjMap = new Map();
      if (Array.isArray(init.subjects)) {
        for (const s of init.subjects) {
          const sid = Number(s.id);
          if (Number.isSafeInteger(sid) && sid > 0) {
            subjMap.set(sid, s);
          }
        }
      }
      const state = {
        termId: init.term_id ? String(init.term_id) : '',
        direction: init.direction || 'b',
        subjects: subjMap,
      };
      rowsState.push(state);

      const tr = document.createElement('tr');
      tr.className = 'dm-rel-row';

      // 1. Relation term select
      const tdTerm = document.createElement('td');
      const termSel = document.createElement('select');
      termSel.style.width = '100%';
      const emptyOpt = document.createElement('option');
      emptyOpt.value = '';
      emptyOpt.textContent = '---------';
      termSel.appendChild(emptyOpt);
      for (const rt of relTerms) {
        const opt = document.createElement('option');
        opt.value = String(rt.id);
        opt.textContent = rt.label;
        if (String(rt.id) === state.termId) opt.selected = true;
        termSel.appendChild(opt);
      }
      termSel.addEventListener('change', () => {
        state.termId = termSel.value;
        syncHidden();
      });
      tdTerm.appendChild(termSel);
      tr.appendChild(tdTerm);

      // 2. Direction select
      const tdDir = document.createElement('td');
      const dirSel = document.createElement('select');
      dirSel.style.width = '100%';
      for (const d of directions) {
        const opt = document.createElement('option');
        opt.value = d.value;
        opt.textContent = d.label;
        if (d.value === state.direction) opt.selected = true;
        dirSel.appendChild(opt);
      }
      dirSel.addEventListener('change', () => {
        state.direction = dirSel.value;
        syncHidden();
      });
      tdDir.appendChild(dirSel);
      tr.appendChild(tdDir);

      // 3. Multi-entity subjects picker
      const tdSubj = document.createElement('td');
      const wrap = document.createElement('div');
      wrap.className = 'dm-picker-wrap';
      const chips = document.createElement('div');
      chips.className = 'dm-picker-chips';
      const controls = document.createElement('div');
      controls.className = 'dm-picker-controls';

      const kindSel = document.createElement('select');
      kindSel.className = 'dm-picker-kind';
      kindSel.title = 'Фильтр по типу субъекта';
      for (const kf of KIND_FILTERS) {
        const opt = document.createElement('option');
        opt.value = kf.value;
        opt.textContent = kf.label;
        kindSel.appendChild(opt);
      }

      const searchInp = document.createElement('input');
      searchInp.type = 'search';
      searchInp.className = 'dm-picker-input';
      searchInp.placeholder = '🔍 Добавить субъекты (врач, диагноз, пациент, #ID)…';
      searchInp.autocomplete = 'off';

      controls.appendChild(kindSel);
      controls.appendChild(searchInp);

      const dropdown = document.createElement('div');
      dropdown.className = 'dm-picker-dropdown';
      dropdown.hidden = true;

      function renderSubjChips() {
        chips.replaceChildren();
        for (const item of state.subjects.values()) {
          const chip = document.createElement('span');
          chip.className = 'dm-term-chip';
          const txt = document.createElement('span');
          const prefix = item.type_label ? `${item.type_label}: ` : '';
          txt.textContent = `${prefix}${item.label || '#' + item.id} (#${item.id})`;
          const rm = document.createElement('button');
          rm.type = 'button';
          rm.className = 'dm-term-chip-rm';
          rm.textContent = '×';
          rm.title = 'Убрать субъект';
          rm.addEventListener('click', () => {
            state.subjects.delete(Number(item.id));
            renderSubjChips();
            syncHidden();
          });
          chip.appendChild(txt);
          chip.appendChild(rm);
          chips.appendChild(chip);
        }
      }

      const lookup = attachLiveLookup({
        input: searchInp,
        dropdown,
        fetchItems: async (q, signal) => {
          const u = new URL(lookupUrl, window.location.origin);
          if (q) u.searchParams.set('q', q);
          if (kindSel.value) u.searchParams.set('kind', kindSel.value);
          const r = await fetch(u.pathname + u.search, { credentials: 'same-origin', signal });
          if (!r.ok) return [];
          const data = await r.json();
          return (data.results || []).filter(item => !state.subjects.has(Number(item.id)));
        },
        onSelect: item => {
          state.subjects.set(Number(item.id), item);
          renderSubjChips();
          syncHidden();
        },
      });

      kindSel.addEventListener('change', () => {
        if (!dropdown.hidden) lookup.refresh();
      });

      renderSubjChips();
      wrap.appendChild(chips);
      wrap.appendChild(controls);
      wrap.appendChild(dropdown);
      tdSubj.appendChild(wrap);
      tr.appendChild(tdSubj);

      // 4. Remove row button
      const tdRm = document.createElement('td');
      tdRm.className = 'dm-col-center';
      const rmBtn = document.createElement('button');
      rmBtn.type = 'button';
      rmBtn.className = 'dm-row-remove-btn';
      rmBtn.textContent = '×';
      rmBtn.title = 'Удалить строку отношения';
      rmBtn.addEventListener('click', () => {
        const idx = rowsState.indexOf(state);
        if (idx !== -1) rowsState.splice(idx, 1);
        tr.remove();
        syncHidden();
      });
      tdRm.appendChild(rmBtn);
      tr.appendChild(tdRm);

      tbody.appendChild(tr);
      syncHidden();
    }

    if (Array.isArray(initialRows) && initialRows.length > 0) {
      for (const r of initialRows) addRow(r);
    } else {
      addRow();
    }

    addBtn?.addEventListener('click', () => addRow());
    document.getElementById('datamart-admin-form')?.addEventListener('submit', syncHidden);
  }

  function initDataMartSlugPrepopulate() {
    const form = document.getElementById('datamart-admin-form');
    const nameInput = document.getElementById('id_name');
    const slugInput = document.getElementById('id_slug');
    if (form?.dataset.isAdd !== '1' || !nameInput || !slugInput) return;
    const RUS = {
      а:'a', б:'b', в:'v', г:'g', д:'d', е:'e', ё:'yo', ж:'zh', з:'z', и:'i', й:'y',
      к:'k', л:'l', м:'m', н:'n', о:'o', п:'p', р:'r', с:'s', т:'t', у:'u', ф:'f',
      х:'kh', ц:'ts', ч:'ch', ш:'sh', щ:'shch', ъ:'', ы:'y', ь:'', э:'e', ю:'yu', я:'ya',
    };
    let slugTouched = slugInput.value.trim().length > 0;
    slugInput.addEventListener('input', () => {
      slugTouched = slugInput.value.trim().length > 0;
    });
    nameInput.addEventListener('input', () => {
      if (slugTouched) return;
      const lower = nameInput.value.toLowerCase();
      let out = '';
      for (const ch of lower) out += Object.hasOwn(RUS, ch) ? RUS[ch] : ch;
      slugInput.value = out
        .replace(/[^a-z0-9_-]+/g, '-')
        .replace(/-{2,}/g, '-')
        .slice(0, 64)
        .replace(/^[-_]+|[-_]+$/g, '');
    });
  }

  function bootDataMartWidgets() {
    initDataMartSlugPrepopulate();
    for (const widget of document.querySelectorAll('.dm-terms-widget')) {
      initWidget(widget);
    }
    initPermissionsInline();
    initRelationsInline();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootDataMartWidgets);
  } else {
    bootDataMartWidgets();
  }
})();
