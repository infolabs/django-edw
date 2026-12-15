/* Dynamic Raw ID + server-side search & lazy on-demand tree picker for TermAdmin parent,
   plus live Cyrillic-to-Latin slug auto-transliteration on add form. */
(() => {
  'use strict';

  function bootThemeParent() {
    const widget = document.getElementById('parent-widget');
    const idInput = document.getElementById('id_parent_id');
    const toggleBtn = document.getElementById('parent-picker-toggle');
    const topBtn = document.getElementById('parent-top-btn');
    const closeBtn = document.getElementById('parent-picker-close');
    const panel = document.getElementById('parent-picker-panel');
    const searchInput = document.getElementById('parent-search');
    const searchResults = document.getElementById('parent-search-results');
    const lazyTree = document.getElementById('parent-lazy-tree');
    const resolvedWrap = document.getElementById('parent-resolved');
    const parentCard = document.getElementById('parent-card');
    const parentPath = document.getElementById('parent-path');
    const parentAdd = document.getElementById('parent-add');
    const statusEl = document.getElementById('parent-status');

    // 1. Live Cyrillic/Latin slug prepopulation on Add form
    const editorForm = document.querySelector('form.theme-editor');
    const nameInput = document.getElementById('id_name');
    const slugInput = document.getElementById('id_slug');
    if (editorForm?.dataset.isAdd === '1' && nameInput && slugInput) {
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

    if (!widget || !idInput || !toggleBtn || !panel || !searchInput || !searchResults || !lazyTree) return;

    const lookupUrl = widget.dataset.lookupUrl;
    const excludeId = widget.dataset.excludeId || '';

    let treeLoaded = false;
    let searchTimer = null;
    let rawIdTimer = null;
    let activeSearchAbort = null;

    toggleBtn.hidden = false;
    if (topBtn) topBtn.hidden = false;

    function setStatus(text, isError = false) {
      if (!statusEl) return;
      statusEl.textContent = text;
      statusEl.dataset.error = isError ? '1' : '0';
    }

    function clearParentSelection() {
      idInput.value = '';
      if (resolvedWrap) resolvedWrap.hidden = true;
      setStatus('Выбран верхний уровень (корневой термин).', false);
      highlightSelectedInTree('');
    }

    function applyParentSelection(item, announce = true) {
      idInput.value = String(item.id);
      if (resolvedWrap) resolvedWrap.hidden = false;
      if (parentCard && parentCard.dataset.pattern) {
        parentCard.href = parentCard.dataset.pattern.replace('987654321', String(item.id));
        parentCard.textContent = item.name;
      }
      if (parentPath) parentPath.textContent = `(${item.path})`;
      if (parentAdd) {
        const dest = new URL(parentAdd.href, window.location.origin);
        dest.searchParams.set('parent', String(item.id));
        parentAdd.href = dest.pathname + dest.search;
      }
      if (announce) setStatus(`Выбран родитель: ${item.name} (№ ${item.id})`, false);
      highlightSelectedInTree(String(item.id));
    }

    function highlightSelectedInTree(selectedId) {
      for (const btn of lazyTree.querySelectorAll('.theme-pick-node')) {
        btn.classList.toggle('is-selected', selectedId !== '' && btn.dataset.id === selectedId);
      }
    }

    function buildUrl(params) {
      const u = new URL(lookupUrl, window.location.origin);
      for (const [k, v] of Object.entries(params)) {
        if (v !== undefined && v !== null && v !== '') u.searchParams.set(k, String(v));
      }
      if (excludeId) u.searchParams.set('exclude', excludeId);
      return u.pathname + u.search;
    }

    idInput.addEventListener('input', () => {
      if (rawIdTimer) clearTimeout(rawIdTimer);
      const val = idInput.value.trim();
      if (!val) {
        if (resolvedWrap) resolvedWrap.hidden = true;
        setStatus('Верхний уровень (без родителя).', false);
        highlightSelectedInTree('');
        return;
      }
      if (!/^[1-9][0-9]{0,9}$/.test(val)) {
        setStatus('Введите положительный числовой ID или оставьте поле пустым для корня.', true);
        return;
      }
      rawIdTimer = setTimeout(async () => {
        try {
          const resp = await fetch(buildUrl({ id: val }), { credentials: 'same-origin' });
          if (!resp.ok) return;
          const data = await resp.json();
          if (data.item) {
            applyParentSelection(data.item, false);
            setStatus('', false);
          } else {
            setStatus(`Термин № ${val} не найден или недоступен как родитель.`, true);
          }
        } catch (_) {
          /* ignore transient typing fetch error */
        }
      }, 180);
    });

    if (topBtn) {
      topBtn.addEventListener('click', () => {
        clearParentSelection();
        closePanel();
      });
    }

    function renderTreeBranch(items, container, hasMore = false) {
      container.replaceChildren();
      const ul = document.createElement('ul');
      ul.className = 'theme-lazy-ul';
      for (const item of items) {
        const li = document.createElement('li');
        li.className = 'theme-lazy-li';

        const row = document.createElement('div');
        row.className = 'theme-lazy-row';

        const exp = document.createElement('button');
        exp.type = 'button';
        exp.className = 'theme-lazy-exp';
        if (item.has_children) {
          exp.textContent = '▶';
          exp.title = 'Раскрыть дочерние термины';
          exp.setAttribute('aria-expanded', 'false');
        } else {
          exp.textContent = '·';
          exp.disabled = true;
          exp.setAttribute('aria-hidden', 'true');
        }

        const pick = document.createElement('button');
        pick.type = 'button';
        pick.className = 'theme-pick-node';
        pick.dataset.id = String(item.id);
        if (String(item.id) === idInput.value.trim()) pick.classList.add('is-selected');
        const titleSpan = document.createElement('span');
        titleSpan.className = 'theme-pick-name';
        titleSpan.textContent = item.name;
        const metaSpan = document.createElement('span');
        metaSpan.className = 'theme-pick-meta';
        metaSpan.textContent = `№ ${item.id} · ${item.path}`;
        pick.append(titleSpan, metaSpan);
        pick.addEventListener('click', () => {
          applyParentSelection(item);
          closePanel();
        });

        const subBox = document.createElement('div');
        subBox.className = 'theme-lazy-sub';
        subBox.hidden = true;

        if (item.has_children) {
          let loaded = false;
          exp.addEventListener('click', async () => {
            const open = !subBox.hidden;
            if (open) {
              subBox.hidden = true;
              exp.textContent = '▶';
              exp.setAttribute('aria-expanded', 'false');
              return;
            }
            subBox.hidden = false;
            exp.textContent = '▼';
            exp.setAttribute('aria-expanded', 'true');
            if (loaded) return;
            subBox.textContent = 'Загрузка…';
            try {
              const resp = await fetch(buildUrl({ node: item.id }), { credentials: 'same-origin' });
              if (!resp.ok) throw new Error();
              const data = await resp.json();
              loaded = true;
              renderTreeBranch(data.children || [], subBox, Boolean(data.has_more));
            } catch (_) {
              subBox.textContent = 'Не удалось загрузить ветвь.';
            }
          });
        }

        row.append(exp, pick);
        li.append(row, subBox);
        ul.appendChild(li);
      }
      container.appendChild(ul);
      if (hasMore) {
        const hint = document.createElement('p');
        hint.className = 'theme-picker-hint';
        hint.textContent = 'Показаны первые 100 узлов уровня — используйте строку поиска выше для точного фильтра.';
        container.appendChild(hint);
      }
    }

    async function ensureInitialTree() {
      if (treeLoaded) return;
      lazyTree.textContent = 'Загрузка дерева…';
      try {
        const resp = await fetch(buildUrl({}), { credentials: 'same-origin' });
        if (!resp.ok) throw new Error();
        const data = await resp.json();
        treeLoaded = true;
        lazyTree.replaceChildren();
        const roots = data.roots || (data.root ? [data.root] : []);
        if (!roots.length) {
          lazyTree.textContent = 'Доступных узлов нет.';
          return;
        }
        renderTreeBranch(roots, lazyTree, Boolean(data.has_more));
      } catch (_) {
        lazyTree.textContent = 'Не удалось загрузить дерево терминов.';
      }
    }

    function renderSearchResults(items) {
      searchResults.replaceChildren();
      if (!items.length) {
        const empty = document.createElement('p');
        empty.className = 'theme-picker-hint';
        empty.textContent = 'Ничего не найдено.';
        searchResults.appendChild(empty);
        return;
      }
      const ul = document.createElement('ul');
      ul.className = 'theme-lazy-ul';
      for (const item of items) {
        const li = document.createElement('li');
        li.className = 'theme-lazy-li';
        const pick = document.createElement('button');
        pick.type = 'button';
        pick.className = 'theme-pick-node';
        pick.dataset.id = String(item.id);
        if (String(item.id) === idInput.value.trim()) pick.classList.add('is-selected');
        const tSpan = document.createElement('span');
        tSpan.className = 'theme-pick-name';
        tSpan.textContent = item.name;
        const mSpan = document.createElement('span');
        mSpan.className = 'theme-pick-meta';
        mSpan.textContent = `№ ${item.id} · ${item.path}`;
        pick.append(tSpan, mSpan);
        pick.addEventListener('click', () => {
          applyParentSelection(item);
          closePanel();
        });
        li.appendChild(pick);
        ul.appendChild(li);
      }
      searchResults.appendChild(ul);
    }

    searchInput.addEventListener('input', () => {
      if (searchTimer) clearTimeout(searchTimer);
      if (activeSearchAbort) activeSearchAbort.abort();
      const q = searchInput.value.trim();
      if (!q) {
        searchResults.hidden = true;
        lazyTree.hidden = false;
        return;
      }
      searchTimer = setTimeout(async () => {
        const ctrl = new AbortController();
        activeSearchAbort = ctrl;
        try {
          const resp = await fetch(buildUrl({ q }), {
            credentials: 'same-origin',
            signal: ctrl.signal,
          });
          if (!resp.ok) throw new Error();
          const data = await resp.json();
          lazyTree.hidden = true;
          searchResults.hidden = false;
          renderSearchResults(data.results || []);
        } catch (err) {
          if (err?.name !== 'AbortError') {
            lazyTree.hidden = true;
            searchResults.hidden = false;
            searchResults.textContent = 'Ошибка поиска.';
          }
        }
      }, 150);
    });

    function openPanel() {
      panel.hidden = false;
      toggleBtn.setAttribute('aria-expanded', 'true');
      void ensureInitialTree();
      requestAnimationFrame(() => searchInput.focus());
    }

    function closePanel() {
      panel.hidden = true;
      toggleBtn.setAttribute('aria-expanded', 'false');
    }

    toggleBtn.addEventListener('click', () => {
      if (panel.hidden) openPanel();
      else closePanel();
    });
    closeBtn?.addEventListener('click', closePanel);
    panel.addEventListener('keydown', ev => {
      if (ev.key === 'Escape') {
        ev.stopPropagation();
        closePanel();
        toggleBtn.focus();
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootThemeParent);
  } else {
    bootThemeParent();
  }
})();
