/* GoGen MDM / django-edw bulk operations interactive helpers (DOMContentLoaded safe). */
(function () {
  'use strict';

  function bootBulkActionForm() {
    const form = document.getElementById('edw-bulk-action-form');
    if (!form) return;

    // 1. Live filter & quick check/uncheck for CheckboxSelectMultiple lists
    document.querySelectorAll('[data-bulk-choice-scroll]').forEach(function (rowEl) {
      const listEl = rowEl.querySelector('.bulk-field-control > ul');
      if (!listEl) return;
      const checkboxes = Array.from(listEl.querySelectorAll('input[type="checkbox"]'));
      if (checkboxes.length === 0) return;

      const searchInput = rowEl.querySelector('[data-bulk-choice-search]');
      const selectVisibleBtn = rowEl.querySelector('[data-bulk-choice-select-visible]');
      const clearAllBtn = rowEl.querySelector('[data-bulk-choice-clear]');
      const counterEl = rowEl.querySelector('[data-bulk-choice-counter]');

      function updateCounter() {
        if (!counterEl) return;
        const checked = checkboxes.filter(function (cb) { return cb.checked; }).length;
        counterEl.textContent = 'Отмечено: ' + checked + ' из ' + checkboxes.length;
      }

      checkboxes.forEach(function (cb) {
        cb.addEventListener('change', updateCounter);
      });
      updateCounter();

      if (searchInput) {
        searchInput.addEventListener('input', function () {
          const q = searchInput.value.trim().toLowerCase();
          Array.from(listEl.children).forEach(function (li) {
            const txt = (li.textContent || '').toLowerCase();
            li.hidden = Boolean(q && txt.indexOf(q) === -1);
          });
        });
      }

      if (selectVisibleBtn) {
        selectVisibleBtn.addEventListener('click', function () {
          Array.from(listEl.children).forEach(function (li) {
            if (!li.hidden) {
              const cb = li.querySelector('input[type="checkbox"]');
              if (cb) cb.checked = true;
            }
          });
          updateCounter();
        });
      }

      if (clearAllBtn) {
        clearAllBtn.addEventListener('click', function () {
          checkboxes.forEach(function (cb) { cb.checked = false; });
          updateCounter();
        });
      }
    });

    // 2. AJAX target autocomplete & chips for BulkRelationsForm
    const targetInput = document.getElementById('id_target_ids_text');
    const pickerEl = document.getElementById('bulk-relation-picker');
    if (targetInput && pickerEl) {
      const knownLabels = new Map();
      const quickBtns = Array.from(pickerEl.querySelectorAll('[data-append-target-id]'));
      quickBtns.forEach(function (btn) {
        const id = Number(btn.getAttribute('data-append-target-id'));
        const lbl = btn.getAttribute('data-target-label') || ('#' + id);
        if (id > 0) knownLabels.set(id, lbl);
      });

      const chipsWrap = document.getElementById('bulk-target-chips');

      function parseTargetIds() {
        const seen = new Set();
        const out = [];
        (targetInput.value || '').split(/[\s,;]+/).forEach(function (tok) {
          if (/^\d+$/.test(tok)) {
            const n = Number(tok);
            if (n > 0 && !seen.has(n)) {
              seen.add(n);
              out.push(n);
            }
          }
        });
        return out;
      }

      function writeTargetIds(ids) {
        targetInput.value = ids.join(', ');
        syncTargetUi();
      }

      function toggleTargetId(id, label) {
        if (label) knownLabels.set(id, label);
        const cur = parseTargetIds();
        const idx = cur.indexOf(id);
        if (idx === -1) cur.push(id);
        else cur.splice(idx, 1);
        writeTargetIds(cur);
      }

      function addTargetId(id, label) {
        if (label) knownLabels.set(id, label);
        const cur = parseTargetIds();
        if (cur.indexOf(id) === -1) {
          cur.push(id);
          writeTargetIds(cur);
        } else {
          syncTargetUi();
        }
      }

      function syncTargetUi() {
        const ids = parseTargetIds();
        const idSet = new Set(ids);
        quickBtns.forEach(function (btn) {
          const id = Number(btn.getAttribute('data-append-target-id'));
          btn.classList.toggle('is-selected', idSet.has(id));
        });
        if (!chipsWrap) return;
        chipsWrap.textContent = '';
        ids.forEach(function (id) {
          const chip = document.createElement('span');
          chip.className = 'bulk-target-chip';
          const lbl = knownLabels.get(id);
          chip.appendChild(document.createTextNode(lbl ? (lbl + ' (#' + id + ')') : ('Объект #' + id)));
          const rm = document.createElement('button');
          rm.type = 'button';
          rm.title = 'Убрать ID ' + id;
          rm.textContent = '×';
          rm.addEventListener('click', function () {
            writeTargetIds(parseTargetIds().filter(function (x) { return x !== id; }));
          });
          chip.appendChild(rm);
          chipsWrap.appendChild(chip);
        });
      }

      quickBtns.forEach(function (btn) {
        btn.addEventListener('click', function () {
          const id = Number(btn.getAttribute('data-append-target-id'));
          const lbl = btn.getAttribute('data-target-label') || '';
          if (id > 0) toggleTargetId(id, lbl);
        });
      });

      targetInput.addEventListener('input', syncTargetUi);
      syncTargetUi();

      const lookupUrl = pickerEl.getAttribute('data-lookup-url');
      const searchBox = document.getElementById('bulk-rel-search');
      const resultsList = document.getElementById('bulk-rel-results');
      let abortCtrl = null;
      let debounceTimer = null;

      function renderLookupResults(items) {
        if (!resultsList) return;
        resultsList.textContent = '';
        if (!items || items.length === 0) {
          resultsList.hidden = true;
          return;
        }
        items.forEach(function (item) {
          const li = document.createElement('li');
          const main = document.createElement('span');
          main.textContent = item.label + ' (#' + item.id + ')';
          const kind = document.createElement('small');
          kind.textContent = item.type_label || '';
          li.appendChild(main);
          li.appendChild(kind);
          li.addEventListener('click', function () {
            addTargetId(Number(item.id), item.label);
          });
          resultsList.appendChild(li);
        });
        resultsList.hidden = false;
      }

      async function runLookup(q) {
        if (!lookupUrl || !resultsList) return;
        if (abortCtrl) abortCtrl.abort();
        const ctrl = new AbortController();
        abortCtrl = ctrl;
        try {
          const u = new URL(lookupUrl, window.location.origin);
          if (q) u.searchParams.set('q', q);
          const resp = await fetch(u.pathname + u.search, {
            credentials: 'same-origin',
            headers: { Accept: 'application/json' },
            signal: ctrl.signal,
          });
          if (!resp.ok) return;
          const data = await resp.json();
          renderLookupResults(data.results || []);
        } catch (_err) {
          // ignore aborted requests
        }
      }

      if (searchBox) {
        searchBox.addEventListener('focus', function () {
          runLookup(searchBox.value.trim());
        });
        searchBox.addEventListener('input', function () {
          clearTimeout(debounceTimer);
          debounceTimer = setTimeout(function () { runLookup(searchBox.value.trim()); }, 160);
        });
      }
    }

    // 3. Dim value/view_class rows when removing additional marks
    const markModeInputs = Array.from(form.querySelectorAll('input[name="mode"]'));
    const valRow = document.getElementById('bulk-row-value');
    const vclsRow = document.getElementById('bulk-row-view_class');
    if (markModeInputs.length > 0 && valRow) {
      function syncMarkMode() {
        const checked = markModeInputs.find(function (r) { return r.checked; });
        const isRemove = checked && checked.value === 'remove';
        valRow.classList.toggle('bulk-field-row-dimmed', Boolean(isRemove));
        if (vclsRow) vclsRow.classList.toggle('bulk-field-row-dimmed', Boolean(isRemove));
      }
      markModeInputs.forEach(function (r) { r.addEventListener('change', syncMarkMode); });
      syncMarkMode();
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootBulkActionForm);
  } else {
    bootBulkActionForm();
  }
})();
