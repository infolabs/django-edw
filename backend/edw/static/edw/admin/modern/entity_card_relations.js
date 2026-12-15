/* GoGen MDM interactive Characteristics/Marks, Relations (with live AJAX lookup) & Related DataMarts widget */
(function () {
  'use strict';

  function initEntityAttrsWidget(root) {
    if (!root || root.dataset.edwAttrsReady === '1') return;
    root.dataset.edwAttrsReady = '1';

    const hiddenInput = root.querySelector('[data-role="payload-input"]');
    const cfgEl = root.querySelector('script[data-role="config"]');
    if (!hiddenInput || !cfgEl) return;

    let cfg = {};
    try {
      cfg = JSON.parse(cfgEl.textContent || '{}');
    } catch (_err) {
      return;
    }

    let state = { marks: [], relations: [], datamarts: [] };
    try {
      const parsed = JSON.parse(hiddenInput.value || '{}');
      if (parsed && typeof parsed === 'object') {
        state.marks = Array.isArray(parsed.marks) ? parsed.marks : [];
        state.relations = Array.isArray(parsed.relations) ? parsed.relations : [];
        state.datamarts = Array.isArray(parsed.datamarts) ? parsed.datamarts : [];
      }
    } catch (_err) {
      /* keep empty state */
    }

    const appLabel = cfg.app_label || 'edw';
    const lookupUrl = cfg.lookup_url || '';
    const targetMetaMap = new Map();
    (cfg.initial_relations_meta || []).forEach(function (r) {
      if (r && r.id) targetMetaMap.set(Number(r.id), r);
    });

    let markRows = state.marks.map(function (m) {
      return {
        term_id: m.term_id ? Number(m.term_id) : 0,
        value: m.value || '',
        view_class: m.view_class || '',
      };
    });

    let relRows = state.relations.map(function (r) {
      const tid = r.term_id ? Number(r.term_id) : 0;
      const tgt = r.to_entity_id ? Number(r.to_entity_id) : 0;
      return {
        term_id: tid,
        to_entity_id: tgt,
        target:
          targetMetaMap.get(tgt) ||
          (tgt
            ? {
                id: tgt,
                type: 'entity',
                type_label: 'Объект',
                label: 'Объект № ' + tgt,
                admin_url: '/admin/' + appLabel + '/entity/' + tgt + '/change/',
              }
            : null),
      };
    });

    let dmRows = state.datamarts.map(function (id) {
      return { data_mart_id: Number(id) || 0 };
    });

    function syncPayload() {
      const cleanMarks = markRows
        .filter(function (r) {
          return r.term_id || r.value.trim() || r.view_class.trim();
        })
        .map(function (r) {
          return {
            term_id: Number(r.term_id) || 0,
            value: r.value.trim(),
            view_class: r.view_class.trim(),
          };
        });
      const cleanRels = relRows
        .filter(function (r) {
          return r.term_id || r.to_entity_id;
        })
        .map(function (r) {
          return {
            term_id: Number(r.term_id) || 0,
            to_entity_id: Number(r.to_entity_id) || 0,
          };
        });
      const cleanDms = dmRows
        .filter(function (r) {
          return r.data_mart_id;
        })
        .map(function (r) {
          return Number(r.data_mart_id);
        });
      hiddenInput.value = JSON.stringify({
        marks: cleanMarks,
        relations: cleanRels,
        datamarts: cleanDms,
      });
    }

    // 1. Additional Characteristics or Marks
    const marksTbody = root.querySelector('[data-role="marks-tbody"]');
    const addMarkBtn = root.querySelector('[data-role="add-mark"]');

    function renderMarks() {
      if (!marksTbody) return;
      marksTbody.replaceChildren();
      if (!markRows.length) {
        const tr = document.createElement('tr');
        const td = document.createElement('td');
        td.colSpan = 4;
        td.className = 'help';
        td.textContent = 'Дополнительные характеристики или метки не заданы.';
        tr.appendChild(td);
        marksTbody.appendChild(tr);
        syncPayload();
        return;
      }
      markRows.forEach(function (row, idx) {
        const tr = document.createElement('tr');

        const tdTerm = document.createElement('td');
        const sel = document.createElement('select');
        sel.className = 'edw-inline-select edw-mark-term';
        sel.setAttribute('data-gs2-skip', '1');
        const emptyOpt = document.createElement('option');
        emptyOpt.value = '';
        emptyOpt.textContent = '---------';
        sel.appendChild(emptyOpt);
        (cfg.mark_choices || []).forEach(function (ch) {
          const opt = document.createElement('option');
          opt.value = String(ch.id);
          opt.textContent = ch.label;
          if (Number(row.term_id) === Number(ch.id)) opt.selected = true;
          sel.appendChild(opt);
        });
        sel.addEventListener('change', function () {
          row.term_id = sel.value ? Number(sel.value) : 0;
          syncPayload();
        });
        tdTerm.appendChild(sel);

        const tdVal = document.createElement('td');
        const valIn = document.createElement('input');
        valIn.type = 'text';
        valIn.maxLength = 255;
        valIn.className = 'edw-inline-input edw-mark-value';
        valIn.placeholder = 'Текущее значение...';
        valIn.value = row.value;
        valIn.addEventListener('input', function () {
          row.value = valIn.value;
          syncPayload();
        });
        tdVal.appendChild(valIn);

        const tdCls = document.createElement('td');
        const clsIn = document.createElement('input');
        clsIn.type = 'text';
        clsIn.maxLength = 255;
        clsIn.className = 'edw-inline-input edw-mark-vcls';
        clsIn.placeholder = 'Классы CSS через пробел (необязательно)';
        clsIn.value = row.view_class;
        clsIn.addEventListener('input', function () {
          row.view_class = clsIn.value;
          syncPayload();
        });
        tdCls.appendChild(clsIn);

        const tdDel = document.createElement('td');
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'edw-remove-btn';
        delBtn.title = 'Удалить строку';
        delBtn.textContent = '×';
        delBtn.addEventListener('click', function () {
          markRows.splice(idx, 1);
          renderMarks();
        });
        tdDel.appendChild(delBtn);

        tr.append(tdTerm, tdVal, tdCls, tdDel);
        marksTbody.appendChild(tr);
      });
      syncPayload();
    }

    if (addMarkBtn) {
      addMarkBtn.addEventListener('click', function () {
        markRows.push({ term_id: 0, value: '', view_class: '' });
        renderMarks();
      });
    }
    renderMarks();

    // 2. Outgoing Relations (with live AJAX entity lookup)
    const relsTbody = root.querySelector('[data-role="relations-tbody"]');
    const addRelBtn = root.querySelector('[data-role="add-relation"]');

    function renderRelations() {
      if (!relsTbody) return;
      relsTbody.replaceChildren();
      if (!relRows.length) {
        const tr = document.createElement('tr');
        const td = document.createElement('td');
        td.colSpan = 4;
        td.className = 'help';
        td.textContent = 'Исходящие отношения не заданы.';
        tr.appendChild(td);
        relsTbody.appendChild(tr);
        syncPayload();
        return;
      }

      relRows.forEach(function (row, idx) {
        const tr = document.createElement('tr');

        const tdTerm = document.createElement('td');
        const sel = document.createElement('select');
        sel.className = 'edw-inline-select edw-rel-term';
        sel.setAttribute('data-gs2-skip', '1');
        const emptyOpt = document.createElement('option');
        emptyOpt.value = '';
        emptyOpt.textContent = '---------';
        sel.appendChild(emptyOpt);
        (cfg.relation_choices || []).forEach(function (ch) {
          const opt = document.createElement('option');
          opt.value = String(ch.id);
          opt.textContent = ch.label;
          if (Number(row.term_id) === Number(ch.id)) opt.selected = true;
          sel.appendChild(opt);
        });
        sel.addEventListener('change', function () {
          row.term_id = sel.value ? Number(sel.value) : 0;
          syncPayload();
        });
        tdTerm.appendChild(sel);

        const tdTarget = document.createElement('td');
        tdTarget.className = 'edw-lookup-cell';
        const tdLink = document.createElement('td');

        function updateTargetCell() {
          tdTarget.replaceChildren();
          tdLink.replaceChildren();
          if (row.to_entity_id && row.target) {
            const chip = document.createElement('span');
            chip.className = 'edw-target-chip';
            const badge = document.createElement('span');
            badge.className = 'edw-badge';
            badge.textContent = row.target.type_label || 'Объект';
            const txt = document.createElement('span');
            txt.textContent = '#' + row.to_entity_id + ' · ' + (row.target.label || '');
            const clr = document.createElement('button');
            clr.type = 'button';
            clr.className = 'edw-target-clear';
            clr.title = 'Сбросить выбранный объект';
            clr.textContent = '×';
            clr.addEventListener('click', function () {
              row.to_entity_id = 0;
              row.target = null;
              syncPayload();
              updateTargetCell();
            });
            chip.append(badge, txt, clr);
            tdTarget.appendChild(chip);

            const url =
              row.target.admin_url ||
              '/admin/' + appLabel + '/' + (row.target.type || 'entity') + '/' + row.to_entity_id + '/change/';
            const a = document.createElement('a');
            a.href = url;
            a.textContent = 'Открыть карточку ↗';
            tdLink.appendChild(a);
          } else {
            const inp = document.createElement('input');
            inp.type = 'text';
            inp.className = 'edw-inline-input edw-rel-lookup-input';
            inp.placeholder = 'Поиск цели по ID, названию, имени...';
            const dd = document.createElement('div');
            dd.className = 'edw-lookup-dropdown';
            dd.hidden = true;

            let timer = null;
            function queryLookup(qStr) {
              if (!lookupUrl) return;
              fetch(lookupUrl + '?q=' + encodeURIComponent(qStr || ''), { credentials: 'same-origin' })
                .then(function (r) {
                  return r.ok ? r.json() : { results: [] };
                })
                .then(function (data) {
                  dd.replaceChildren();
                  const items = (data && data.results) || [];
                  if (!items.length) {
                    const none = document.createElement('div');
                    none.className = 'help';
                    none.style.padding = '.45rem .65rem';
                    none.textContent = 'Объекты не найдены.';
                    dd.appendChild(none);
                  } else {
                    items.forEach(function (it) {
                      const btn = document.createElement('button');
                      btn.type = 'button';
                      btn.className = 'edw-lookup-option';
                      btn.textContent = '[' + (it.type_label || it.type) + '] #' + it.id + ' — ' + it.label;
                      btn.addEventListener('mousedown', function (ev) {
                        ev.preventDefault();
                        const meta = {
                          id: Number(it.id),
                          type: it.type || 'entity',
                          type_label: it.type_label || 'Объект',
                          label: it.label || 'Объект № ' + it.id,
                          admin_url:
                            '/admin/' + appLabel + '/' + (it.type || 'entity') + '/' + it.id + '/change/',
                        };
                        targetMetaMap.set(meta.id, meta);
                        row.to_entity_id = meta.id;
                        row.target = meta;
                        syncPayload();
                        updateTargetCell();
                      });
                      dd.appendChild(btn);
                    });
                  }
                  dd.hidden = false;
                })
                .catch(function () {
                  dd.hidden = true;
                });
            }

            inp.addEventListener('focus', function () {
              queryLookup(inp.value.trim());
            });
            inp.addEventListener('input', function () {
              clearTimeout(timer);
              timer = setTimeout(function () {
                queryLookup(inp.value.trim());
              }, 160);
            });
            inp.addEventListener('blur', function () {
              setTimeout(function () {
                dd.hidden = true;
              }, 150);
            });

            tdTarget.append(inp, dd);
            tdLink.textContent = '—';
          }
        }
        updateTargetCell();

        const tdDel = document.createElement('td');
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'edw-remove-btn';
        delBtn.title = 'Удалить отношение';
        delBtn.textContent = '×';
        delBtn.addEventListener('click', function () {
          relRows.splice(idx, 1);
          renderRelations();
        });
        tdDel.appendChild(delBtn);

        tr.append(tdTerm, tdTarget, tdLink, tdDel);
        relsTbody.appendChild(tr);
      });
      syncPayload();
    }

    if (addRelBtn) {
      addRelBtn.addEventListener('click', function () {
        relRows.push({ term_id: 0, to_entity_id: 0, target: null });
        renderRelations();
      });
    }
    renderRelations();

    // 3. Related DataMarts
    const dmsTbody = root.querySelector('[data-role="datamarts-tbody"]');
    const addDmBtn = root.querySelector('[data-role="add-datamart"]');
    const dmById = new Map(
      (cfg.datamart_choices || []).map(function (d) {
        return [Number(d.id), d];
      })
    );

    function renderDataMarts() {
      if (!dmsTbody) return;
      dmsTbody.replaceChildren();
      if (!dmRows.length) {
        const tr = document.createElement('tr');
        const td = document.createElement('td');
        td.colSpan = 3;
        td.className = 'help';
        td.textContent = 'Явно привязанные витрины данных не заданы.';
        tr.appendChild(td);
        dmsTbody.appendChild(tr);
        syncPayload();
        return;
      }

      dmRows.forEach(function (row, idx) {
        const tr = document.createElement('tr');

        const tdSel = document.createElement('td');
        const sel = document.createElement('select');
        sel.className = 'edw-inline-select edw-dm-select';
        sel.setAttribute('data-gs2-skip', '1');
        const emptyOpt = document.createElement('option');
        emptyOpt.value = '';
        emptyOpt.textContent = '---------';
        sel.appendChild(emptyOpt);
        (cfg.datamart_choices || []).forEach(function (ch) {
          const opt = document.createElement('option');
          opt.value = String(ch.id);
          opt.textContent = ch.label;
          if (Number(row.data_mart_id) === Number(ch.id)) opt.selected = true;
          sel.appendChild(opt);
        });

        const tdLink = document.createElement('td');
        function updateDmLink() {
          tdLink.replaceChildren();
          const meta = dmById.get(Number(row.data_mart_id));
          if (meta && meta.admin_url) {
            const a = document.createElement('a');
            a.href = meta.admin_url;
            a.textContent = 'Открыть витрину ↗';
            tdLink.appendChild(a);
          } else {
            tdLink.textContent = '—';
          }
        }

        sel.addEventListener('change', function () {
          row.data_mart_id = sel.value ? Number(sel.value) : 0;
          syncPayload();
          updateDmLink();
        });
        updateDmLink();
        tdSel.appendChild(sel);

        const tdDel = document.createElement('td');
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'edw-remove-btn';
        delBtn.title = 'Отвязать витрину данных';
        delBtn.textContent = '×';
        delBtn.addEventListener('click', function () {
          dmRows.splice(idx, 1);
          renderDataMarts();
        });
        tdDel.appendChild(delBtn);

        tr.append(tdSel, tdLink, tdDel);
        dmsTbody.appendChild(tr);
      });
      syncPayload();
    }

    if (addDmBtn) {
      addDmBtn.addEventListener('click', function () {
        dmRows.push({ data_mart_id: 0 });
        renderDataMarts();
      });
    }
    renderDataMarts();

    root.closest('form')?.addEventListener('submit', syncPayload);
  }

  function bootEntityAttrsWidgets() {
    document.querySelectorAll('.edw-entity-attrs-wrap').forEach(initEntityAttrsWidget);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootEntityAttrsWidgets);
  } else {
    bootEntityAttrsWidgets();
  }
})();
