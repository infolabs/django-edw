/* GoGen MDM interactive Characteristics/Marks, Paginated Outgoing & Server-Paginated Incoming Relations, and Related DataMarts */
(function () {
  'use strict';

  function buildPageNumbers(current, total) {
    if (total <= 7) {
      const all = [];
      for (let i = 1; i <= total; i++) all.push(i);
      return all;
    }
    const pages = [1];
    const start = Math.max(2, current - 1);
    const end = Math.min(total - 1, current + 1);
    if (start > 2) pages.push('…');
    for (let p = start; p <= end; p++) pages.push(p);
    if (end < total - 1) pages.push('…');
    pages.push(total);
    return pages;
  }

  function renderPagerBar(container, opts) {
    if (!container) return;
    const page = Number(opts.page) || 1;
    const numPages = Math.max(1, Number(opts.numPages) || 1);
    const total = Number(opts.total) || 0;
    const startIdx = Number(opts.startIndex) || 0;
    const endIdx = Number(opts.endIndex) || 0;
    const onPage = opts.onPage;

    container.replaceChildren();
    if (total <= 0 || numPages <= 1) {
      container.hidden = true;
      return;
    }
    container.hidden = false;

    const info = document.createElement('span');
    info.className = 'edw-rel-pager-info';
    info.textContent = 'Показано ' + startIdx + '–' + endIdx + ' из ' + total + ' (стр. ' + page + ' из ' + numPages + ')';

    const btns = document.createElement('div');
    btns.className = 'edw-rel-pager-btns';

    const prevBtn = document.createElement('button');
    prevBtn.type = 'button';
    prevBtn.className = 'edw-pager-btn';
    prevBtn.textContent = '← Назад';
    prevBtn.disabled = page <= 1;
    prevBtn.addEventListener('click', function () {
      if (page > 1) onPage(page - 1);
    });
    btns.appendChild(prevBtn);

    buildPageNumbers(page, numPages).forEach(function (item) {
      if (item === '…') {
        const ell = document.createElement('span');
        ell.className = 'edw-pager-ellipsis';
        ell.textContent = '…';
        btns.appendChild(ell);
        return;
      }
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'edw-pager-btn' + (item === page ? ' is-current' : '');
      b.textContent = String(item);
      if (item === page) {
        b.disabled = true;
      } else {
        b.addEventListener('click', function () {
          onPage(item);
        });
      }
      btns.appendChild(b);
    });

    const nextBtn = document.createElement('button');
    nextBtn.type = 'button';
    nextBtn.className = 'edw-pager-btn';
    nextBtn.textContent = 'Далее →';
    nextBtn.disabled = page >= numPages;
    nextBtn.addEventListener('click', function () {
      if (page < numPages) onPage(page + 1);
    });
    btns.appendChild(nextBtn);

    container.append(info, btns);
  }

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
    const backwardUrl = cfg.backward_url || '';
    const entityId = Number(cfg.entity_id || 0);
    const relLabelById = new Map(
      (cfg.relation_choices || []).map(function (c) {
        return [Number(c.id), String(c.label || '')];
      })
    );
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

    // -----------------------------------------------------------------------
    // 1. Additional Characteristics or Marks
    // -----------------------------------------------------------------------
    const marksTbody = root.querySelector('[data-role="marks-tbody"]');
    const addMarkBtn = root.querySelector('[data-role="add-mark"]');
    const marksSection = marksTbody ? marksTbody.closest('.edw-card-subsection') : null;

    function renderMarks() {
      if (!marksTbody) return;
      marksTbody.replaceChildren();
      if (marksSection) {
        marksSection.classList.toggle('is-out-empty', !markRows.length);
      }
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

    // -----------------------------------------------------------------------
    // 2A. Outgoing Relations (editable, with AJAX lookup + client pagination)
    // -----------------------------------------------------------------------
    const relsTbody = root.querySelector('[data-role="relations-tbody"]');
    const addRelBtn = root.querySelector('[data-role="add-relation"]');
    const relsSection = relsTbody ? relsTbody.closest('.edw-card-subsection') : null;
    if (relsSection) {
      relsSection.classList.toggle('has-backward-relations', !!relsSection.querySelector('[data-role="backward-box"]'));
    }
    const outToolbar = root.querySelector('[data-role="out-rel-toolbar"]');
    const outSearch = root.querySelector('[data-role="out-rel-search"]');
    const outPageSizeSel = root.querySelector('[data-role="out-rel-pagesize"]');
    const outPager = root.querySelector('[data-role="out-rel-pager"]');
    let outPage = 1;
    let outPageSize = 15;
    let outQuery = '';

    function matchesOutFilter(row) {
      if (!outQuery) return true;
      if (!row.term_id && !row.to_entity_id) return true; // keep newly added blank row visible
      const termTxt = (relLabelById.get(Number(row.term_id)) || '').toLowerCase();
      const tgtTxt = row.target
        ? ('#' + row.to_entity_id + ' ' + (row.target.label || '') + ' ' + (row.target.type_label || '')).toLowerCase()
        : String(row.to_entity_id || '');
      return termTxt.includes(outQuery) || tgtTxt.includes(outQuery);
    }

    function renderRelations() {
      if (!relsTbody) return;
      relsTbody.replaceChildren();
      if (relsSection) {
        relsSection.classList.toggle('is-out-empty', !relRows.length);
      }
      if (outToolbar) {
        outToolbar.hidden = !(relRows.length > 15 || outQuery.length > 0);
      }

      if (!relRows.length) {
        if (outPager) outPager.hidden = true;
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

      const filteredIndices = [];
      relRows.forEach(function (r, idx) {
        if (matchesOutFilter(r)) filteredIndices.push(idx);
      });

      if (!filteredIndices.length) {
        if (outPager) outPager.hidden = true;
        const tr = document.createElement('tr');
        const td = document.createElement('td');
        td.colSpan = 4;
        td.className = 'help';
        td.textContent = 'По запросу исходящие отношения не найдены.';
        tr.appendChild(td);
        relsTbody.appendChild(tr);
        syncPayload();
        return;
      }

      const numPages = Math.max(1, Math.ceil(filteredIndices.length / outPageSize));
      if (outPage > numPages) outPage = numPages;
      if (outPage < 1) outPage = 1;
      const startOffset = (outPage - 1) * outPageSize;
      const pageIndices = filteredIndices.slice(startOffset, startOffset + outPageSize);

      pageIndices.forEach(function (idx) {
        const row = relRows[idx];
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

      renderPagerBar(outPager, {
        page: outPage,
        numPages: numPages,
        total: filteredIndices.length,
        startIndex: startOffset + 1,
        endIndex: startOffset + pageIndices.length,
        onPage: function (p) {
          outPage = p;
          renderRelations();
        },
      });
      syncPayload();
    }

    if (outSearch) {
      outSearch.addEventListener('input', function () {
        outQuery = outSearch.value.trim().toLowerCase();
        outPage = 1;
        renderRelations();
      });
    }
    if (outPageSizeSel) {
      outPageSizeSel.addEventListener('change', function () {
        outPageSize = Number(outPageSizeSel.value) || 15;
        outPage = 1;
        renderRelations();
      });
    }
    if (addRelBtn) {
      addRelBtn.addEventListener('click', function () {
        outQuery = '';
        if (outSearch) outSearch.value = '';
        relRows.push({ term_id: 0, to_entity_id: 0, target: null });
        outPage = Math.max(1, Math.ceil(relRows.length / outPageSize));
        renderRelations();
      });
    }
    renderRelations();

    // -----------------------------------------------------------------------
    // 2B. Incoming Backward Relations (server-side AJAX paginated & filterable)
    // -----------------------------------------------------------------------
    const bwdBox = root.querySelector('[data-role="backward-box"]');
    if (bwdBox && entityId > 0) {
      const bwdTbody = bwdBox.querySelector('[data-role="bwd-tbody"]');
      const bwdPager = bwdBox.querySelector('[data-role="bwd-pager"]');
      const bwdTermFilter = bwdBox.querySelector('[data-role="bwd-term-filter"]');
      const bwdSearch = bwdBox.querySelector('[data-role="bwd-search"]');
      const bwdPageSizeSel = bwdBox.querySelector('[data-role="bwd-pagesize"]');
      const bwdTotalEl = bwdBox.querySelector('[data-role="bwd-total"]');
      const bwdWarehouseLink = bwdBox.querySelector('[data-role="bwd-warehouse-link"]');
      const baseWarehouseUrl = cfg.warehouse_rel_url || '';

      let bwdPage = 1;
      let bwdPageSize = 15;
      let bwdTermId = '';
      let bwdQuery = '';
      let bwdSearchTimer = null;
      let bwdReqSeq = 0;
      let facetsPopulated = false;

      function syncWarehouseLink() {
        if (!bwdWarehouseLink || !baseWarehouseUrl) return;
        const u = new URL(baseWarehouseUrl, window.location.origin);
        if (bwdTermId) u.searchParams.set('rel_term', bwdTermId);
        else u.searchParams.delete('rel_term');
        bwdWarehouseLink.href = u.pathname + u.search;
      }

      function renderBackwardData(data) {
        if (!bwdTbody || !data) return;
        if (bwdTotalEl && typeof data.total_all === 'number') {
          bwdTotalEl.textContent = String(data.total_all);
        }
        if (!facetsPopulated && bwdTermFilter && Array.isArray(data.term_facets)) {
          facetsPopulated = true;
          bwdTermFilter.replaceChildren();
          const allOpt = document.createElement('option');
          allOpt.value = '';
          allOpt.textContent = 'Все типы отношений (' + (data.total_all || 0) + ')';
          bwdTermFilter.appendChild(allOpt);
          data.term_facets.forEach(function (f) {
            const opt = document.createElement('option');
            opt.value = String(f.id);
            opt.textContent = f.name + ' (' + f.count + ')';
            bwdTermFilter.appendChild(opt);
          });
        }

        bwdTbody.replaceChildren();
        const rows = data.rows || [];
        if (!rows.length) {
          const tr = document.createElement('tr');
          const td = document.createElement('td');
          td.colSpan = 4;
          td.className = 'help';
          td.textContent = 'По выбранным условиям входящие отношения не найдены.';
          tr.appendChild(td);
          bwdTbody.appendChild(tr);
        } else {
          rows.forEach(function (rel) {
            const tr = document.createElement('tr');

            const tdDir = document.createElement('td');
            const badge = document.createElement('span');
            badge.className = 'edw-badge';
            badge.textContent = 'Входящее (обратное)';
            tdDir.appendChild(badge);

            const tdTerm = document.createElement('td');
            tdTerm.textContent = rel.term_name || '';

            const tdType = document.createElement('td');
            tdType.textContent = rel.type_label || '';

            const tdLink = document.createElement('td');
            const a = document.createElement('a');
            a.href = rel.admin_url || '#';
            a.textContent = '#' + rel.entity_id + ' · ' + (rel.label || '');
            tdLink.appendChild(a);

            tr.append(tdDir, tdTerm, tdType, tdLink);
            bwdTbody.appendChild(tr);
          });
        }

        bwdPage = Number(data.page) || 1;
        renderPagerBar(bwdPager, {
          page: bwdPage,
          numPages: Number(data.num_pages) || 1,
          total: Number(data.filtered_total) || 0,
          startIndex: Number(data.start_index) || 0,
          endIndex: Number(data.end_index) || 0,
          onPage: function (targetPage) {
            fetchBackwardPage(targetPage);
          },
        });
      }

      function fetchBackwardPage(targetPage) {
        if (!backwardUrl) return;
        const reqId = ++bwdReqSeq;

        const u = new URL(backwardUrl, window.location.origin);
        u.searchParams.set('entity_id', String(entityId));
        u.searchParams.set('page', String(targetPage));
        u.searchParams.set('page_size', String(bwdPageSize));
        if (bwdTermId) u.searchParams.set('term_id', bwdTermId);
        if (bwdQuery) u.searchParams.set('q', bwdQuery);

        fetch(u.pathname + u.search, {
          credentials: 'same-origin',
        })
          .then(function (r) {
            return r.ok ? r.json() : null;
          })
          .then(function (data) {
            if (reqId !== bwdReqSeq) return;
            if (data && data.status === 'ok') {
              renderBackwardData(data);
            }
          })
          .catch(function () {
            /* ignore transient network error */
          });
      }

      if (bwdTermFilter) {
        bwdTermFilter.addEventListener('change', function () {
          bwdTermId = bwdTermFilter.value;
          syncWarehouseLink();
          fetchBackwardPage(1);
        });
      }
      if (bwdPageSizeSel) {
        bwdPageSizeSel.addEventListener('change', function () {
          bwdPageSize = Number(bwdPageSizeSel.value) || 15;
          fetchBackwardPage(1);
        });
      }
      if (bwdSearch) {
        bwdSearch.addEventListener('input', function () {
          clearTimeout(bwdSearchTimer);
          bwdSearchTimer = setTimeout(function () {
            bwdQuery = bwdSearch.value.trim();
            fetchBackwardPage(1);
          }, 180);
        });
        bwdSearch.addEventListener('keydown', function (ev) {
          if (ev.key === 'Enter') {
            ev.preventDefault();
            clearTimeout(bwdSearchTimer);
            bwdQuery = bwdSearch.value.trim();
            fetchBackwardPage(1);
          }
        });
      }

      // Render preloaded Page 1 immediately (0 extra round-trips on open)
      renderBackwardData(cfg.backward_initial || null);
    }

    // -----------------------------------------------------------------------
    // 3. Related DataMarts
    // -----------------------------------------------------------------------
    const dmsTbody = root.querySelector('[data-role="datamarts-tbody"]');
    const addDmBtn = root.querySelector('[data-role="add-datamart"]');
    const dmsSection = dmsTbody ? dmsTbody.closest('.edw-card-subsection') : null;
    const dmById = new Map(
      (cfg.datamart_choices || []).map(function (d) {
        return [Number(d.id), d];
      })
    );

    function renderDataMarts() {
      if (!dmsTbody) return;
      dmsTbody.replaceChildren();
      if (dmsSection) {
        dmsSection.classList.toggle('is-out-empty', !dmRows.length);
      }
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
