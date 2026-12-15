/* Autonomous Jinn/EDW-compatible term-tree sidebar filter (lazy load_on_demand + search, 0 dependencies). */
(() => {
  'use strict';

  function bootEntityFilters() {
  const container = document.getElementById('entity-terms-tree');
  const treeRoot = document.getElementById('ef-tree-root');
  const searchResults = document.getElementById('ef-search-results');
  const searchInput = document.getElementById('ef-term-search');
  const clearLink = document.getElementById('clear_rubric_filter');
  if (!container || !treeRoot || !searchResults) return;

  const treeUrl = container.dataset.treeUrl || '';
  const initialCsv = (container.dataset.selected || '').trim();
  // Map of positive term ID -> boolean (true = excluded NOT, false = included)
  const selectedMap = new Map();
  if (initialCsv) {
    for (const raw of initialCsv.split(',')) {
      const n = Number(raw);
      if (Number.isSafeInteger(n) && n !== 0) {
        selectedMap.set(Math.abs(n), n < 0);
      }
    }
  }

  let navTimer = null;
  let searchTimer = null;
  let searchAbort = null;
  let lpTimer = null;
  let lpStart = null;
  let suppressClickUntil = 0;

  function serializeSelectedCsv() {
    const out = [];
    for (const [id, excluded] of selectedMap.entries()) {
      out.push(excluded ? -id : id);
    }
    return out.join(',');
  }

  function applyFilterNavigation() {
    if (navTimer) clearTimeout(navTimer);
    navTimer = setTimeout(() => {
      const params = new URLSearchParams(window.location.search);
      params.delete('p'); // reset to page 1 when changing term filter
      if (selectedMap.size > 0) {
        params.set('terms', serializeSelectedCsv());
      } else {
        params.delete('terms');
      }
      const qs = params.toString();
      window.location.href = window.location.pathname + (qs ? '?' + qs : '');
    }, 140);
  }

  function syncCheckboxStates() {
    for (const cb of container.querySelectorAll('input.ef-checkbox')) {
      const id = Number(cb.value);
      const has = selectedMap.has(id);
      const isExcluded = Boolean(has && selectedMap.get(id));
      const checked = Boolean(has && !isExcluded);
      cb.checked = checked;
      const row = cb.closest('.ef-row');
      if (row) {
        row.classList.toggle('is-checked', checked);
        row.classList.toggle('is-excluded', isExcluded);
      }
    }
    // Set indeterminate indicator on folder checkboxes that contain a checked/excluded descendant
    const folderLis = [...treeRoot.querySelectorAll('li.ef-node')].reverse();
    for (const li of folderLis) {
      const ownCb = li.querySelector(':scope > .ef-row > input.ef-checkbox');
      const ownRow = li.querySelector(':scope > .ef-row');
      const subBox = li.querySelector(':scope > .ef-children');
      if (!ownCb || !subBox) continue;
      if (ownCb.checked || (ownRow && ownRow.classList.contains('is-excluded'))) {
        ownCb.indeterminate = false;
      } else {
        const hasCheckedDesc = [...subBox.querySelectorAll('input.ef-checkbox')]
          .some(c => c.checked || c.indeterminate || c.closest('.ef-row')?.classList.contains('is-excluded'));
        ownCb.indeterminate = hasCheckedDesc;
      }
    }
  }

  function buildQueryUrl(params) {
    const u = new URL(treeUrl, window.location.origin);
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null && v !== '') u.searchParams.set(k, String(v));
    }
    return u.pathname + u.search;
  }

  function createNodeRow(node, { showPathHint = false, idPrefix = 'ef-term-' } = {}) {
    const li = document.createElement('li');
    li.className = 'ef-node';
    li.dataset.termId = String(node.id);

    const row = document.createElement('div');
    row.className = 'ef-row';
    if (selectedMap.has(node.id)) {
      row.classList.add(selectedMap.get(node.id) ? 'is-excluded' : 'is-checked');
    }

    let toggler = null;
    if (node.has_children && !showPathHint) {
      const badge = document.createElement('span');
      badge.className = 'ef-rule-badge';
      badge.title = `Семантическое правило: ${node.rule_label}`;
      if (node.icon) {
        const img = document.createElement('img');
        img.src = node.icon;
        img.alt = `Семантическое правило: ${node.rule_label}`;
        img.width = 13;
        img.height = 13;
        badge.appendChild(img);
      }
      if (node.overlay) {
        const ov = document.createElement('img');
        ov.className = 'ef-overlay';
        ov.src = node.overlay;
        ov.alt = '';
        ov.width = 13;
        ov.height = 13;
        badge.appendChild(ov);
      }
      toggler = document.createElement('button');
      toggler.type = 'button';
      toggler.className = 'ef-toggler';
      toggler.textContent = node.expanded ? '▼' : '▶';
      toggler.setAttribute('aria-expanded', node.expanded ? 'true' : 'false');
      toggler.title = node.expanded ? 'Свернуть' : 'Раскрыть';
      row.append(badge, toggler);
    } else if (!showPathHint) {
      const pad = document.createElement('span');
      pad.className = 'ef-leaf-pad';
      pad.setAttribute('aria-hidden', 'true');
      row.appendChild(pad);
    }

    function toggleExclude() {
      if (selectedMap.get(node.id) === true) {
        selectedMap.delete(node.id);
      } else {
        selectedMap.set(node.id, true);
      }
      syncCheckboxStates();
      applyFilterNavigation();
    }

    const cbId = `${idPrefix}${node.id}`;
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.className = 'ef-checkbox';
    cb.id = cbId;
    cb.value = String(node.id);
    cb.checked = selectedMap.get(node.id) === false;
    cb.addEventListener('click', e => {
      if (Date.now() < suppressClickUntil) {
        e.preventDefault();
        return;
      }
      if (e.altKey) {
        e.preventDefault();
        toggleExclude();
        return;
      }
      if (selectedMap.get(node.id) === true) {
        e.preventDefault();
        selectedMap.delete(node.id);
        syncCheckboxStates();
        applyFilterNavigation();
      }
    });
    cb.addEventListener('change', () => {
      if (selectedMap.get(node.id) === true) {
        selectedMap.delete(node.id);
      } else if (cb.checked) {
        selectedMap.set(node.id, false);
      } else {
        selectedMap.delete(node.id);
      }
      syncCheckboxStates();
      applyFilterNavigation();
    });

    const label = document.createElement('label');
    label.className = 'ef-label';
    label.htmlFor = cbId;
    label.title = `Термин id:${node.id}. Семантическое правило: ${node.rule_label} (${node.path}) · Alt + клик — исключить`;
    label.textContent = node.name;
    label.addEventListener('click', e => {
      if (Date.now() < suppressClickUntil) {
        e.preventDefault();
        return;
      }
      if (e.altKey) {
        e.preventDefault();
        toggleExclude();
        return;
      }
      if (selectedMap.get(node.id) === true) {
        e.preventDefault();
        selectedMap.delete(node.id);
        syncCheckboxStates();
        applyFilterNavigation();
      }
    });
    if (showPathHint) {
      const pathSpan = document.createElement('span');
      pathSpan.className = 'ef-path-hint';
      pathSpan.textContent = node.path;
      label.appendChild(pathSpan);
    }

    const exclBtn = document.createElement('button');
    exclBtn.type = 'button';
    exclBtn.className = 'ef-excl-btn';
    exclBtn.textContent = '−';
    exclBtn.title = 'Исключить (Alt + клик)';
    exclBtn.setAttribute('aria-label', `Исключить ${node.name}`);
    exclBtn.addEventListener('click', e => {
      e.preventDefault();
      e.stopPropagation();
      toggleExclude();
    });

    row.addEventListener('pointerdown', e => {
      if (e.pointerType !== 'touch' && e.pointerType !== 'pen') return;
      if (e.target.closest('.ef-toggler, .ef-excl-btn')) return;
      if (lpTimer) clearTimeout(lpTimer);
      lpStart = { x: e.clientX || 0, y: e.clientY || 0 };
      lpTimer = setTimeout(() => {
        lpTimer = null;
        lpStart = null;
        suppressClickUntil = Date.now() + 650;
        toggleExclude();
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

    row.append(cb, label, exclBtn);
    li.appendChild(row);

    if (node.has_children && !showPathHint && toggler) {
      const subBox = document.createElement('div');
      subBox.className = 'ef-children';
      subBox.hidden = !node.expanded;
      let loaded = Array.isArray(node.children);
      if (loaded) {
        renderBranch(node.children, subBox, false);
      }
      toggler.addEventListener('click', async () => {
        const isOpen = !subBox.hidden;
        if (isOpen) {
          subBox.hidden = true;
          toggler.textContent = '▶';
          toggler.setAttribute('aria-expanded', 'false');
          toggler.title = 'Раскрыть';
          return;
        }
        subBox.hidden = false;
        toggler.textContent = '▼';
        toggler.setAttribute('aria-expanded', 'true');
        toggler.title = 'Свернуть';
        if (loaded) return;
        const msg = document.createElement('p');
        msg.className = 'ef-status';
        msg.textContent = 'Загрузка…';
        subBox.replaceChildren(msg);
        try {
          const resp = await fetch(buildQueryUrl({ node: node.id }), { credentials: 'same-origin' });
          if (!resp.ok) throw new Error();
          const data = await resp.json();
          loaded = true;
          renderBranch(data.children || [], subBox, Boolean(data.has_more));
          syncCheckboxStates();
        } catch (_) {
          const err = document.createElement('p');
          err.className = 'ef-status';
          err.textContent = 'Не удалось загрузить термины.';
          subBox.replaceChildren(err);
        }
      });
      li.appendChild(subBox);
    }

    return li;
  }

  function renderBranch(nodes, targetEl, hasMore) {
    targetEl.replaceChildren();
    if (!nodes.length) {
      const empty = document.createElement('p');
      empty.className = 'ef-status';
      empty.textContent = 'Дочерних терминов нет.';
      targetEl.appendChild(empty);
      return;
    }
    const ul = document.createElement('ul');
    ul.className = 'ef-tree';
    for (const node of nodes) {
      ul.appendChild(createNodeRow(node));
    }
    targetEl.appendChild(ul);
    if (hasMore) {
      const more = document.createElement('p');
      more.className = 'ef-status';
      more.textContent = 'Показаны первые 150 узлов — уточните через поиск выше.';
      targetEl.appendChild(more);
    }
  }

  async function loadInitialTree() {
    const loading = document.createElement('p');
    loading.className = 'ef-status';
    loading.textContent = 'Загрузка терминов…';
    treeRoot.replaceChildren(loading);
    try {
      const resp = await fetch(
        buildQueryUrl({ selected: serializeSelectedCsv() }),
        { credentials: 'same-origin' }
      );
      if (!resp.ok) throw new Error();
      const data = await resp.json();
      renderBranch(data.nodes || [], treeRoot, false);
      syncCheckboxStates();
    } catch (_) {
      const err = document.createElement('p');
      err.className = 'ef-status';
      err.textContent = 'Не удалось загрузить дерево терминов.';
      treeRoot.replaceChildren(err);
    }
  }

  clearLink?.addEventListener('click', ev => {
    ev.preventDefault();
    selectedMap.clear();
    const params = new URLSearchParams(window.location.search);
    params.delete('terms');
    params.delete('p');
    const qs = params.toString();
    window.location.href = window.location.pathname + (qs ? '?' + qs : '');
  });

  searchInput?.addEventListener('input', () => {
    if (searchTimer) clearTimeout(searchTimer);
    if (searchAbort) searchAbort.abort();
    const q = searchInput.value.trim();
    if (!q) {
      searchResults.hidden = true;
      treeRoot.hidden = false;
      syncCheckboxStates();
      return;
    }
    searchTimer = setTimeout(async () => {
      const ctrl = new AbortController();
      searchAbort = ctrl;
      try {
        const resp = await fetch(buildQueryUrl({ q }), {
          credentials: 'same-origin',
          signal: ctrl.signal,
        });
        if (!resp.ok) throw new Error();
        const data = await resp.json();
        treeRoot.hidden = true;
        searchResults.hidden = false;
        searchResults.replaceChildren();
        const items = data.results || [];
        if (!items.length) {
          const empty = document.createElement('p');
          empty.className = 'ef-status';
          empty.textContent = 'Термины не найдены.';
          searchResults.appendChild(empty);
          return;
        }
        const ul = document.createElement('ul');
        ul.className = 'ef-tree';
        for (const item of items) {
          ul.appendChild(createNodeRow(item, { showPathHint: true, idPrefix: 'ef-search-' }));
        }
        searchResults.appendChild(ul);
        syncCheckboxStates();
      } catch (err) {
        if (err?.name !== 'AbortError') {
          treeRoot.hidden = true;
          searchResults.hidden = false;
          searchResults.textContent = 'Ошибка поиска.';
        }
      }
    }, 150);
  });

  void loadInitialTree();

  // -------------------------------------------------------------------------
  // Autonomous Jinn-style EntityRelationFilter ('Отношение') widget
  // -------------------------------------------------------------------------
  const relBlock = document.getElementById('entity-relation-filter');
  if (relBlock) {
    const lookupUrl = relBlock.dataset.lookupUrl || '';
    const relInput = document.getElementById('ef-rel-input');
    const relTermSelect = document.getElementById('ef-rel-term');
    const relDropdown = document.getElementById('ef-rel-dropdown');
    const relPickBtn = document.getElementById('ef-rel-pick-btn');
    const relClearBtn = document.getElementById('ef-rel-clear-btn');
    const relBadge = document.getElementById('ef-rel-badge');
    const relSubmit = document.getElementById('ef-rel-submit');

    let chosenSubjId = (relBlock.dataset.selectedSubj || '').trim();
    let relTimer = null;
    let relAbort = null;

    function selectRelationSubject(item) {
      chosenSubjId = String(item.id);
      if (relInput) relInput.value = chosenSubjId;
      if (relBadge) {
        relBadge.textContent = `${item.label} (#${item.id})`;
        relBadge.hidden = false;
      }
      if (relClearBtn) relClearBtn.hidden = false;
      if (relDropdown) relDropdown.hidden = true;
    }

    async function fetchRelationSuggestions(q) {
      if (!lookupUrl || !relDropdown) return;
      if (relAbort) relAbort.abort();
      const ctrl = new AbortController();
      relAbort = ctrl;
      const u = new URL(lookupUrl, window.location.origin);
      if (q) u.searchParams.set('q', q);
      try {
        const resp = await fetch(u.pathname + u.search, {
          credentials: 'same-origin',
          signal: ctrl.signal,
        });
        if (!resp.ok) throw new Error();
        const data = await resp.json();
        const items = data.results || [];
        relDropdown.replaceChildren();
        if (!items.length) {
          const empty = document.createElement('div');
          empty.className = 'ef-rel-empty';
          empty.textContent = 'Объекты не найдены.';
          relDropdown.appendChild(empty);
        } else {
          for (const item of items) {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'ef-rel-option';
            const titleSpan = document.createElement('span');
            titleSpan.className = 'ef-rel-opt-title';
            titleSpan.textContent = item.label;
            const metaSpan = document.createElement('span');
            metaSpan.className = 'ef-rel-opt-meta';
            metaSpan.textContent = `${item.type_label} · #${item.id}`;
            btn.append(titleSpan, metaSpan);
            btn.addEventListener('click', () => selectRelationSubject(item));
            relDropdown.appendChild(btn);
          }
        }
        relDropdown.hidden = false;
      } catch (err) {
        if (err?.name !== 'AbortError') {
          relDropdown.hidden = true;
        }
      }
    }

    function submitRelationFilter() {
      const rawVal = (relInput?.value || '').trim();
      const finalId = /^[1-9][0-9]{0,9}$/.test(rawVal) ? rawVal : chosenSubjId;
      const params = new URLSearchParams(window.location.search);
      params.delete('p');
      if (finalId && /^[1-9][0-9]{0,9}$/.test(finalId)) {
        params.set('rel_subj', finalId);
        const termVal = (relTermSelect?.value || '').trim();
        if (termVal && /^[1-9][0-9]{0,9}$/.test(termVal)) {
          params.set('rel_term', termVal);
        } else {
          params.delete('rel_term');
        }
      } else {
        params.delete('rel_subj');
        params.delete('rel_term');
      }
      const qs = params.toString();
      window.location.href = window.location.pathname + (qs ? '?' + qs : '');
    }

    relInput?.addEventListener('input', () => {
      const val = relInput.value.trim();
      if (/^[1-9][0-9]{0,9}$/.test(val)) {
        chosenSubjId = val;
      } else {
        chosenSubjId = '';
      }
      if (relClearBtn) relClearBtn.hidden = !val;
      if (relTimer) clearTimeout(relTimer);
      relTimer = setTimeout(() => {
        void fetchRelationSuggestions(val);
      }, 140);
    });

    relInput?.addEventListener('keydown', ev => {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        submitRelationFilter();
      } else if (ev.key === 'Escape' && relDropdown) {
        relDropdown.hidden = true;
      }
    });

    relPickBtn?.addEventListener('click', () => {
      if (relDropdown && !relDropdown.hidden) {
        relDropdown.hidden = true;
      } else {
        void fetchRelationSuggestions((relInput?.value || '').trim());
        relInput?.focus();
      }
    });

    relClearBtn?.addEventListener('click', () => {
      chosenSubjId = '';
      if (relInput) relInput.value = '';
      if (relBadge) {
        relBadge.textContent = '';
        relBadge.hidden = true;
      }
      relClearBtn.hidden = true;
      if (relDropdown) relDropdown.hidden = true;
    });

    relSubmit?.addEventListener('click', submitRelationFilter);

    document.addEventListener('click', ev => {
      if (relDropdown && !relDropdown.hidden && !relBlock.contains(ev.target)) {
        relDropdown.hidden = true;
      }
    });
  }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootEntityFilters);
  } else {
    bootEntityFilters();
  }
})();
