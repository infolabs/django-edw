/* GoGen MDM / EDW Working Term Tree + Interactive System-One (Laya S1) Autotagger Drawer (0 external dependencies). */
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

  function makeEl(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        const val = attrs[k];
        if (val == null || val === false) return;
        if (k === 'className' || k === 'class') {
          node.className = String(val);
        } else if (k === 'hidden') {
          node.hidden = Boolean(val);
        } else if (k === 'disabled') {
          node.disabled = Boolean(val);
        } else if (k === 'checked') {
          node.checked = Boolean(val);
        } else if (k === 'value') {
          node.value = String(val);
        } else if (k === 'type' || k === 'name' || k === 'id' || k === 'title') {
          node[k] = String(val);
        } else {
          node.setAttribute(k, String(val));
        }
      });
    }
    if (children != null) {
      const list = Array.isArray(children) ? children : [children];
      list.forEach(function (ch) {
        if (ch == null || ch === false) return;
        node.appendChild(typeof ch === 'string' || typeof ch === 'number' ? document.createTextNode(String(ch)) : ch);
      });
    }
    return node;
  }

  function resolveS1Adapter(widget) {
    const adapters = window.EDW_S1_ADAPTERS;
    if (!Array.isArray(adapters)) return null;
    for (let i = 0; i < adapters.length; i += 1) {
      const ad = adapters[i];
      if (ad && typeof ad.match === 'function' && ad.match(widget)) {
        return ad;
      }
    }
    return null;
  }

  function getCsrfToken() {
    const inp = document.querySelector('input[name="csrfmiddlewaretoken"]');
    if (inp && inp.value) return inp.value;
    const m = document.cookie.match(/(?:^|;\s*)[A-Za-z0-9_]*csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }

  function readFormField(names) {
    for (let i = 0; i < names.length; i += 1) {
      const fieldEl = document.getElementById('id_' + names[i]);
      if (fieldEl && typeof fieldEl.value === 'string' && fieldEl.value.trim()) {
        return fieldEl.value.trim();
      }
    }
    return '';
  }

  function readDraftEdwAttributes(scopeRoot) {
    const root = scopeRoot || document;
    const out = { marks: null, relations: null };
    const attrsInput = root.querySelector('.edw-entity-attrs-wrap input[data-role="payload-input"]');
    if (attrsInput && attrsInput.value) {
      try {
        const parsed = JSON.parse(attrsInput.value);
        if (parsed && typeof parsed === 'object') {
          if (Array.isArray(parsed.marks)) out.marks = parsed.marks;
          if (Array.isArray(parsed.relations)) out.relations = parsed.relations;
        }
      } catch (_e) {
        /* ignore malformed draft JSON */
      }
    }
    const marksJsonIn = root.querySelector('input[name="marks_json"]');
    if (out.marks === null && marksJsonIn && marksJsonIn.value) {
      out.marks = safeParse(marksJsonIn.value, null);
    }
    const relsJsonIn = root.querySelector('input[name="relations_json"]');
    if (out.relations === null && relsJsonIn && relsJsonIn.value) {
      out.relations = safeParse(relsJsonIn.value, null);
    }
    return out;
  }

  function mountS1Autotagger(ctx) {
    const widget = ctx.widget;
    const toolbar = widget.querySelector('.edw-tree-toolbar');
    const treeWrap = ctx.treeContainer;
    if (!toolbar || !treeWrap || widget.dataset.s1AutotagMounted === '1') return;

    const adapter = resolveS1Adapter(widget);
    if (widget.dataset.s1Enabled !== '1' && !adapter) return;
    widget.dataset.s1AutotagMounted = '1';

    const counterEl = ctx.treeCounter;
    let btnResetTimer = null;
    let activeRunId = 0;

    const btnIcon = makeEl('span', { className: 'edw-s1-btn-icon', 'aria-hidden': 'true' }, '✨');
    const btnLabel = makeEl('span', { className: 'edw-s1-btn-label' }, 'Авторазметка ИИ (S1)');
    const defaultTitle =
      'Проанализировать объект через System-One (Laya S1) с защитой Zero-PII и расставить рекомендуемые термины в дереве';
    const s1Btn = makeEl(
      'button',
      {
        type: 'button',
        'data-role': 's1-autotag-btn',
        className: 'edw-s1-autotag-btn',
        title: (adapter && typeof adapter.getButtonTitle === 'function' && adapter.getButtonTitle(widget)) || defaultTitle,
      },
      [btnIcon, btnLabel]
    );

    const s1Status = makeEl('span', {
      'data-role': 's1-status',
      className: 'edw-s1-status',
    });

    if (counterEl) {
      toolbar.insertBefore(s1Btn, counterEl);
      toolbar.insertBefore(s1Status, counterEl);
    } else {
      toolbar.appendChild(s1Btn);
      toolbar.appendChild(s1Status);
    }

    const progressTrack = makeEl(
      'div',
      { className: 'edw-s1-progress-track', 'aria-hidden': 'true', hidden: true },
      [makeEl('div', { className: 'edw-s1-progress-bar' })]
    );
    widget.insertBefore(progressTrack, treeWrap);

    const drawer = makeEl('div', {
      'data-role': 's1-drawer',
      className: 'edw-s1-drawer',
      hidden: true,
    });
    widget.insertBefore(drawer, treeWrap);

    widget._edwS1RefreshAdapterMeta = function () {
      const curAdapter = resolveS1Adapter(widget);
      if (curAdapter && typeof curAdapter.getButtonTitle === 'function') {
        const customTitle = curAdapter.getButtonTitle(widget);
        if (customTitle) s1Btn.title = customTitle;
      }
    };

    function setButtonState(mode, labelText) {
      if (btnResetTimer) {
        clearTimeout(btnResetTimer);
        btnResetTimer = null;
      }
      s1Btn.classList.remove('is-loading', 'is-success');
      if (mode === 'loading') {
        s1Btn.disabled = true;
        s1Btn.setAttribute('aria-busy', 'true');
        s1Btn.classList.add('is-loading');
        btnIcon.className = 'edw-s1-spinner';
        btnIcon.textContent = '';
        btnLabel.textContent = labelText || 'Идёт ИИ-разметка…';
        progressTrack.hidden = false;
        widget.classList.add('is-ai-loading');
      } else if (mode === 'success') {
        s1Btn.disabled = false;
        s1Btn.removeAttribute('aria-busy');
        s1Btn.classList.add('is-success');
        btnIcon.className = 'edw-s1-btn-icon';
        btnIcon.textContent = '✓';
        btnLabel.textContent = labelText || 'Отметки расставлены';
        progressTrack.hidden = true;
        widget.classList.remove('is-ai-loading');
        btnResetTimer = setTimeout(function () {
          s1Btn.classList.remove('is-success');
          btnIcon.textContent = '✨';
          btnLabel.textContent = 'Переразметить ИИ (S1)';
        }, 4200);
      } else {
        s1Btn.disabled = false;
        s1Btn.removeAttribute('aria-busy');
        btnIcon.className = 'edw-s1-btn-icon';
        btnIcon.textContent = '✨';
        btnLabel.textContent = labelText || 'Авторазметка ИИ (S1)';
        progressTrack.hidden = true;
        widget.classList.remove('is-ai-loading');
      }
    }

    function clearTreeAiMarkers() {
      treeWrap
        .querySelectorAll('.edw-tree-row.is-ai-applied, .edw-tree-row.is-ai-new, .edw-tree-row.is-ai-confirmed')
        .forEach(function (r) {
          r.classList.remove('is-ai-applied', 'is-ai-new', 'is-ai-confirmed');
        });
      treeWrap.querySelectorAll('.edw-tree-ai-badge, .edw-s1-badge').forEach(function (b) {
        b.remove();
      });
    }

    function expandAncestorsForCheckbox(cb) {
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

    function attachTreeAiBadge(cb, kind, pct) {
      const row = cb ? cb.closest('.edw-tree-row') : null;
      const lbl = cb ? cb.closest('.edw-tree-label') : null;
      if (!row || !lbl) return;
      row.classList.remove('is-ai-applied', 'is-ai-new', 'is-ai-confirmed');
      lbl.querySelectorAll('.edw-tree-ai-badge, .edw-s1-badge').forEach(function (b) {
        b.remove();
      });
      if (!kind) return;

      const isNew = kind === 'new';
      row.classList.add('is-ai-applied', isNew ? 'is-ai-new' : 'is-ai-confirmed');
      const text = isNew
        ? '✨ Новая отметка ИИ' + (pct != null ? ' · ' + pct + '%' : '')
        : '✓ Подтверждено ИИ' + (pct != null ? ' · ' + pct + '%' : '');
      lbl.appendChild(
        makeEl('span', { className: 'edw-tree-ai-badge ' + (isNew ? 'is-new' : 'is-confirmed') }, text)
      );
    }

    function scrollTreeRowIntoContainer(targetRow) {
      if (!treeWrap || !targetRow) return;
      const wrapRect = treeWrap.getBoundingClientRect();
      const rowRect = targetRow.getBoundingClientRect();
      if (rowRect.top < wrapRect.top + 16 || rowRect.bottom > wrapRect.bottom - 16) {
        const offset = rowRect.top - wrapRect.top + treeWrap.scrollTop - Math.max(24, wrapRect.height * 0.28);
        treeWrap.scrollTo({ top: Math.max(0, offset), behavior: 'smooth' });
      }
    }

    function captureSnapshot(curAdapter) {
      const checked = new Set(ctx.selectedTerms);
      const extra =
        curAdapter && typeof curAdapter.captureExtraSnapshot === 'function'
          ? curAdapter.captureExtraSnapshot(widget)
          : null;
      return { checkedIds: checked, extra: extra };
    }

    function restoreSnapshot(snap, curAdapter) {
      activeRunId += 1;
      clearTreeAiMarkers();
      ctx.checkboxById.forEach(function (cb, tid) {
        const want = snap.checkedIds.has(tid);
        if (cb.checked !== want) {
          cb.checked = want;
          cb.dispatchEvent(new Event('change', { bubbles: true }));
        }
      });
      if (curAdapter && typeof curAdapter.restoreExtraSnapshot === 'function') {
        curAdapter.restoreExtraSnapshot(widget, snap.extra);
      }
    }

    function applyAndRenderReport(report, preSnapshot, curAdapter) {
      const myRunId = ++activeRunId;
      drawer.replaceChildren();

      const errMsg = report && (report.error || report.detail);
      if (errMsg) {
        s1Status.textContent = 'Ошибка S1: ' + errMsg;
        drawer.hidden = true;
        setButtonState('idle');
        return;
      }

      clearTreeAiMarkers();

      // Clear active search filter so newly ticked branches are immediately visible
      if (ctx.treeSearch && ctx.treeSearch.value) {
        ctx.treeSearch.value = '';
        ctx.filterTree('');
      }

      const allTerms = Array.isArray(report.terms) ? report.terms : [];
      const selectableItems = [];
      const readonlyTerms = [];
      let addedCount = 0;
      let confirmedCount = 0;
      let firstNewRow = null;
      let firstConfirmedRow = null;

      // Apply accepted terms in reverse order so highest-confidence term wins XOR_RULE branches
      allTerms
        .filter(function (t) {
          return t && t.accepted && t.term_id != null;
        })
        .slice()
        .reverse()
        .forEach(function (t) {
          const tid = Number(t.term_id);
          const treeCb = ctx.checkboxById.get(tid);
          if (!treeCb) return;
          expandAncestorsForCheckbox(treeCb);
          if (!treeCb.checked) {
            treeCb.checked = true;
            treeCb.dispatchEvent(new Event('change', { bubbles: true }));
          }
        });

      // Inspect settled checkbox states so XOR-displaced siblings are never miscounted
      allTerms.forEach(function (t) {
        if (!t || t.term_id == null) return;
        const tid = Number(t.term_id);
        const treeCb = ctx.checkboxById.get(tid);
        const pct = Math.round((Number(t.confidence) || 0) * 100);
        if (!treeCb) {
          if (t.accepted) readonlyTerms.push({ term: t, pct: pct });
          return;
        }
        const wasChecked = preSnapshot.checkedIds.has(tid);
        let statusKind = null;
        if (treeCb.checked) {
          expandAncestorsForCheckbox(treeCb);
          if (!wasChecked) {
            addedCount += 1;
            statusKind = 'new';
            attachTreeAiBadge(treeCb, 'new', pct);
            if (!firstNewRow) firstNewRow = treeCb.closest('.edw-tree-row');
          } else {
            confirmedCount += 1;
            statusKind = 'confirmed';
            attachTreeAiBadge(treeCb, 'confirmed', pct);
            if (!firstConfirmedRow) firstConfirmedRow = treeCb.closest('.edw-tree-row');
          }
        }
        selectableItems.push({ term: t, treeCb: treeCb, pct: pct, wasChecked: wasChecked, statusKind: statusKind });
      });

      scrollTreeRowIntoContainer(firstNewRow || firstConfirmedRow);

      const backendLabel = [
        report.backend || 's1',
        report.worker ? report.worker : '',
        report.latency_ms != null ? Math.round(report.latency_ms) + ' мс' : '',
      ]
        .filter(Boolean)
        .join(' · ');

      let summaryHeadline = '';
      let summaryClass = 'edw-s1-summary-badge';
      if (addedCount > 0) {
        summaryHeadline =
          '✓ Расставлено новых отметок: +' +
          addedCount +
          (confirmedCount > 0 ? ' (подтверждено существующих: ' + confirmedCount + ')' : '');
        summaryClass += ' is-added';
        setButtonState('success', 'Расставлено новых: +' + addedCount);
      } else if (confirmedCount > 0) {
        summaryHeadline = '✓ Проверено ИИ: все ' + confirmedCount + ' рекоменд. отметки уже стояли в дереве';
        summaryClass += ' is-confirmed';
        setButtonState('success', 'Проверено ИИ (' + confirmedCount + ')');
      } else {
        summaryHeadline =
          readonlyTerms.length > 0 && !selectableItems.length
            ? 'Проекционные признаки распознаны ИИ (' + readonlyTerms.length + ')'
            : 'Новых уверенных отметок не добавлено — при необходимости отметьте кандидатов ниже';
        summaryClass += ' is-neutral';
        setButtonState('idle', 'Переразметить ИИ (S1)');
      }
      s1Status.textContent = summaryHeadline + ' · ' + backendLabel;

      const headLeft = makeEl('div', { className: 'edw-s1-drawer-title' }, [
        makeEl('span', { className: summaryClass }, summaryHeadline),
        makeEl('span', { className: 'edw-s1-meta-code' }, backendLabel),
      ]);

      const shapeLabels =
        Array.isArray(report.shape_labels) && report.shape_labels.length
          ? report.shape_labels
          : Array.isArray(report.shape)
            ? report.shape
            : [];
      shapeLabels.forEach(function (lbl) {
        headLeft.appendChild(makeEl('span', { className: 'edw-s1-shape-chip' }, String(lbl)));
      });

      const undoBtn = makeEl(
        'button',
        {
          type: 'button',
          className: 'edw-btn-mini',
          title: 'Вернуть выбор терминов к состоянию до нажатия ИИ-авторазметки',
        },
        '↩ Отменить разметку ИИ'
      );
      undoBtn.addEventListener('click', function () {
        restoreSnapshot(preSnapshot, curAdapter);
        drawer.hidden = true;
        s1Status.textContent = 'Авторазметка отменена.';
        setButtonState('idle', 'Авторазметка ИИ (S1)');
      });

      const closeBtn = makeEl(
        'button',
        {
          type: 'button',
          className: 'edw-btn-mini',
          title: 'Скрыть панель сводки (выставленные в дереве галочки сохранятся)',
        },
        'Скрыть ×'
      );
      closeBtn.addEventListener('click', function () {
        drawer.hidden = true;
      });

      drawer.appendChild(
        makeEl('div', { className: 'edw-s1-drawer-head' }, [
          headLeft,
          makeEl('div', { className: 'edw-s1-head-btns' }, [undoBtn, closeBtn]),
        ])
      );

      // Two-way live-synced candidate pills
      const termsWrap = makeEl('div', { className: 'edw-s1-terms-grid' });
      const pillBindings = [];

      function syncAllDrawerPills() {
        if (myRunId !== activeRunId) return;
        pillBindings.forEach(function (b) {
          const isChecked = b.treeCb.checked;
          if (b.pillCb.checked !== isChecked) {
            b.pillCb.checked = isChecked;
          }
          b.pill.classList.toggle('is-selected', isChecked);
          b.pill.classList.toggle('is-newly-added', isChecked && !b.wasChecked);
          const existingTag = b.pill.querySelector('.edw-s1-term-new, .edw-s1-term-already');
          if (existingTag) existingTag.remove();
          if (isChecked) {
            b.pill.appendChild(
              makeEl(
                'span',
                { className: b.wasChecked ? 'edw-s1-term-already' : 'edw-s1-term-new' },
                b.wasChecked ? '✓ стояла' : '✨ новая'
              )
            );
            attachTreeAiBadge(b.treeCb, b.wasChecked ? 'confirmed' : 'new', b.pct);
          } else {
            attachTreeAiBadge(b.treeCb, null, null);
          }
        });
      }

      if (!selectableItems.length) {
        termsWrap.appendChild(
          makeEl('span', { className: 'edw-s1-status' }, 'Подходящих редактируемых рабочих терминов в этой ветви не предложено.')
        );
      } else {
        selectableItems.forEach(function (item) {
          const term = item.term;
          const treeCb = item.treeCb;
          const pct = item.pct;
          const wasChecked = item.wasChecked;
          const isExcluded = term.polarity === 'absent';

          const pillCb = makeEl('input', {
            type: 'checkbox',
            value: String(term.term_id),
            checked: treeCb.checked,
          });

          let tagNode = null;
          if (pillCb.checked && !wasChecked) {
            tagNode = makeEl('span', { className: 'edw-s1-term-new' }, '✨ новая');
          } else if (pillCb.checked && wasChecked) {
            tagNode = makeEl('span', { className: 'edw-s1-term-already' }, '✓ стояла');
          }

          const pill = makeEl(
            'label',
            {
              className:
                'edw-s1-term-pill' +
                (pillCb.checked ? ' is-selected' : '') +
                (pillCb.checked && !wasChecked ? ' is-newly-added' : '') +
                (isExcluded ? ' is-excluded' : ''),
            },
            [
              pillCb,
              makeEl('span', { className: 'edw-s1-term-name' }, String(term.name || term.slug || term.term_id)),
              makeEl('span', { className: 'edw-s1-term-conf' }, pct + '%'),
              isExcluded ? makeEl('span', { className: 'edw-s1-term-excl' }, '⊘ исключено') : null,
              tagNode,
            ]
          );

          pillBindings.push({ pill: pill, pillCb: pillCb, treeCb: treeCb, wasChecked: wasChecked, pct: pct });

          pillCb.addEventListener('change', function () {
            expandAncestorsForCheckbox(treeCb);
            if (treeCb.checked !== pillCb.checked) {
              treeCb.checked = pillCb.checked;
              treeCb.dispatchEvent(new Event('change', { bubbles: true }));
            }
            syncAllDrawerPills();
            if (pillCb.checked) {
              scrollTreeRowIntoContainer(treeCb.closest('.edw-tree-row'));
            }
          });

          treeCb.addEventListener('change', function () {
            if (!drawer.hidden) syncAllDrawerPills();
          });

          termsWrap.appendChild(pill);
        });
      }
      drawer.appendChild(termsWrap);

      // Read-only / projection terms (e.g., HPO / HPO-excluded phenotypes or editorial structural shape flags)
      if (readonlyTerms.length) {
        const roRow = makeEl('div', { className: 'edw-s1-hint-row' }, [
          makeEl('span', { className: 'edw-s1-hint-label' }, 'Проекционные / системные признаки:'),
        ]);
        readonlyTerms.forEach(function (item) {
          const isExcl = item.term.polarity === 'absent';
          roRow.appendChild(
            makeEl(
              'span',
              { className: 'edw-s1-term-pill is-readonly' + (isExcl ? ' is-excluded' : '') },
              [
                makeEl('span', { className: 'edw-s1-term-name' }, String(item.term.name || item.term.slug)),
                makeEl('span', { className: 'edw-s1-term-conf' }, item.pct + '%'),
                isExcl ? makeEl('span', { className: 'edw-s1-term-excl' }, '⊘ исключено') : null,
              ]
            )
          );
        });
        drawer.appendChild(roRow);
      }

      // Family / history polarity observations (clinical ontologies)
      const familyTerms = Array.isArray(report.family_terms) ? report.family_terms : [];
      if (familyTerms.length) {
        drawer.appendChild(
          makeEl('div', { className: 'edw-s1-hint-row' }, [
            makeEl('span', { className: 'edw-s1-hint-label' }, 'Семейный анамнез (у родственников):'),
            makeEl(
              'span',
              {},
              familyTerms
                .map(function (ft) {
                  return (ft.name || ft.slug) + ' (' + Math.round((Number(ft.confidence) || 0) * 100) + '%)';
                })
                .join(', ')
            ),
          ])
        );
      }

      // Specialist routing suggestions (when EDW_AI['routing_resolver'] returns recommended specialists)
      const recDocs =
        report.routing && Array.isArray(report.routing.recommended_doctors)
          ? report.routing.recommended_doctors
          : [];
      if (recDocs.length) {
        drawer.appendChild(
          makeEl('div', { className: 'edw-s1-hint-row' }, [
            makeEl('span', { className: 'edw-s1-hint-label' }, 'Маршрутизация к профильным специалистам:'),
            makeEl(
              'span',
              {},
              recDocs
                .map(function (d) {
                  const pct = d.similarity_pct != null ? ' (' + Math.round(Number(d.similarity_pct)) + '%)' : '';
                  return String(d.label || d.routing_key) + pct;
                })
                .join(' · ')
            ),
          ])
        );
      }

      // Optional domain extension footer (e.g., LayoutTemplate picker in edw-publisher)
      if (curAdapter && typeof curAdapter.renderExtraDrawer === 'function') {
        curAdapter.renderExtraDrawer(widget, drawer, report, preSnapshot.extra, makeEl);
      }

      drawer.hidden = false;
    }

    s1Btn.addEventListener('click', async function () {
      if (s1Btn.disabled) return;
      const curAdapter = resolveS1Adapter(widget);

      let reqUrl = widget.dataset.s1AnalyzeUrl || '/edw/api/ai/analyze-draft/';
      let reqPayload = {};
      let loadingStatus = 'Анализируем объект через System-One (Zero-PII)…';

      if (curAdapter && typeof curAdapter.getAnalyzeRequest === 'function') {
        const reqSpec = curAdapter.getAnalyzeRequest(widget);
        if (!reqSpec) return;
        if (reqSpec.validationMessage) {
          s1Status.textContent = reqSpec.validationMessage;
          return;
        }
        reqUrl = reqSpec.url || reqUrl;
        reqPayload = reqSpec.payload || {};
        if (reqSpec.loadingStatus) loadingStatus = reqSpec.loadingStatus;
      } else {
        const entityId = widget.dataset.entityId || '';
        const mode = widget.dataset.s1Mode || (/\/analyze\/\d+\/?$/.test(reqUrl) ? 'entity' : 'draft');
        const draftAttrs = readDraftEdwAttributes(widget.closest('form') || document);
        if (mode === 'entity') {
          reqPayload = {};
        } else {
          reqPayload = {
            entity_id: entityId || null,
            title: readFormField(['title', 'name', 'entity_name']),
            subtitle: readFormField(['subtitle', 'position_title', 'short_name', 'code']),
            lead: readFormField(['lead', 'headline', 'short_description', 'summary']),
            text: readFormField(['text', 'description', 'content', 'body', 'bio', 'notes']),
          };
          if (Array.isArray(draftAttrs.marks)) reqPayload.marks = draftAttrs.marks;
          if (Array.isArray(draftAttrs.relations)) reqPayload.relations = draftAttrs.relations;
          const hasMarks = Array.isArray(reqPayload.marks) && reqPayload.marks.length > 0;
          const hasRels = Array.isArray(reqPayload.relations) && reqPayload.relations.length > 0;
          if (!reqPayload.entity_id && !reqPayload.title && !reqPayload.lead && !reqPayload.text && !hasMarks && !hasRels) {
            s1Status.textContent = 'Сначала заполните название, описание или характеристики объекта.';
            return;
          }
        }
      }

      const preSnapshot = captureSnapshot(curAdapter);
      setButtonState('loading', 'Идёт ИИ-разметка…');
      s1Status.textContent = loadingStatus;

      try {
        const resp = await fetch(reqUrl, {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            'X-CSRFToken': getCsrfToken(),
            'Content-Type': 'application/json',
            'Accept': 'application/json',
          },
          body: JSON.stringify(reqPayload),
        });
        let report = null;
        try {
          report = await resp.json();
        } catch (_jsonErr) {
          report = null;
        }
        if (!resp.ok) {
          const detail = report && (report.detail || report.error);
          throw new Error(detail ? String(detail) : 'HTTP ' + resp.status);
        }
        applyAndRenderReport(report || {}, preSnapshot, curAdapter);
      } catch (err) {
        setButtonState('idle');
        s1Status.textContent = 'Ошибка анализа: ' + (err && err.message ? err.message : err);
      }
    });
  }

  function initWorkingTermsWidget(widget) {
    if (widget.dataset.treeInitialized === '1') {
      if (widget._edwS1Mount) widget._edwS1Mount();
      if (widget._edwS1RefreshAdapterMeta) widget._edwS1RefreshAdapterMeta();
      return;
    }

    const cfgEl = widget.querySelector('[data-role="config"]');
    const hiddenBox = widget.querySelector('[data-role="hidden-inputs"]');
    const treeContainer = widget.querySelector('[data-role="tree"]');
    const treeCounter = widget.querySelector('[data-role="counter"]');
    const treeSearch = widget.querySelector('[data-role="search"]');
    const btnExpandAll = widget.querySelector('[data-role="expand-all"]');
    const btnCollapseAll = widget.querySelector('[data-role="collapse-all"]');

    const jsonInputSelector = widget.dataset.jsonInputSelector || '';
    const parentForm = widget.closest('form');
    const jsonInput = jsonInputSelector
      ? (parentForm && parentForm.querySelector(jsonInputSelector)) || document.querySelector(jsonInputSelector)
      : null;

    if (!cfgEl || (!hiddenBox && !jsonInput) || !treeContainer) return;
    widget.dataset.treeInitialized = '1';

    const fieldName = widget.dataset.fieldName || 'working_terms';
    const allowXorMulti = widget.dataset.allowXorMultiselect === '1';
    let cfg = {};
    try {
      cfg = JSON.parse(cfgEl.textContent || '{}');
    } catch (_e) {
      return;
    }

    const rawInitialJson =
      widget.dataset.selectedJson !== undefined && widget.dataset.selectedJson !== ''
        ? widget.dataset.selectedJson
        : jsonInput
          ? jsonInput.value
          : '[]';

    const selectedTerms = new Set(
      safeParse(rawInitialJson, [])
        .map(Number)
        .filter(function (n) {
          return n > 0;
        })
    );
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
      const arr = Array.from(selectedTerms).sort(function (a, b) {
        return a - b;
      });
      if (jsonInput) {
        jsonInput.value = JSON.stringify(arr);
        if (hiddenBox) hiddenBox.replaceChildren();
      } else if (hiddenBox) {
        hiddenBox.replaceChildren();
        arr.forEach(function (tid) {
          const inp = document.createElement('input');
          inp.type = 'hidden';
          inp.name = fieldName;
          inp.value = String(tid);
          hiddenBox.appendChild(inp);
        });
      }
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
          ownCb.indeterminate = Array.from(subUl.querySelectorAll('input[type="checkbox"]')).some(function (c) {
            return c.checked || c.indeterminate;
          });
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

    if (parentForm) {
      parentForm.addEventListener('submit', syncHiddenAndStates);
    }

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
        treeContainer.querySelectorAll('ul.edw-tree-children').forEach(function (u) {
          u.hidden = false;
        });
        treeContainer.querySelectorAll('.edw-tree-toggle').forEach(function (b) {
          b.textContent = '▾';
        });
      });
    }
    if (btnCollapseAll) {
      btnCollapseAll.addEventListener('click', function () {
        treeContainer.querySelectorAll('ul.edw-tree-children').forEach(function (u) {
          u.hidden = true;
        });
        treeContainer.querySelectorAll('.edw-tree-toggle').forEach(function (b) {
          b.textContent = '▸';
        });
      });
    }

    const s1Ctx = {
      widget: widget,
      treeContainer: treeContainer,
      treeCounter: treeCounter,
      treeSearch: treeSearch,
      selectedTerms: selectedTerms,
      checkboxById: checkboxById,
      filterTree: filterTree,
    };
    widget._edwS1Mount = function () {
      mountS1Autotagger(s1Ctx);
    };
    mountS1Autotagger(s1Ctx);
  }

  function bootWorkingTermsWidgets() {
    document.querySelectorAll('.edw-working-terms-widget').forEach(initWorkingTermsWidget);
  }

  window.EdwWorkingTerms = {
    boot: bootWorkingTermsWidgets,
    registerS1Adapter: function (adapter) {
      window.EDW_S1_ADAPTERS = window.EDW_S1_ADAPTERS || [];
      window.EDW_S1_ADAPTERS.push(adapter);
      if (document.readyState !== 'loading') {
        bootWorkingTermsWidgets();
      }
    },
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootWorkingTermsWidgets);
  } else {
    bootWorkingTermsWidgets();
  }
})();
