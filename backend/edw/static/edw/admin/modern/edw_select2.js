/* ==========================================================================
   GoGen MDM · Универсальный компонент выбора параметров в стиле Select2
   Поддерживает прогрессивное улучшение <select>, локальных справочников
   и серверного гибридного поиска (FTS + 3-граммы) без внешних библиотек.
   ========================================================================== */
(function () {
  'use strict';

  let uidSeq = 0;
  let openCtrl = null;

  function closeCurrentPicker() {
    if (openCtrl) {
      const c = openCtrl;
      openCtrl = null;
      c.close(false);
    }
  }

  document.addEventListener('pointerdown', (ev) => {
    if (openCtrl && !openCtrl.root.contains(ev.target)) {
      closeCurrentPicker();
    }
  });

  function normText(s) {
    return String(s || '').toLowerCase().replace(/ё/g, 'е');
  }

  function buildWordTriSet(word) {
    const padded = '  ' + word + ' ';
    const out = new Set();
    for (let i = 0; i <= padded.length - 3; i++) {
      out.add(padded.slice(i, i + 3));
    }
    return out;
  }

  function extractWordTriSets(normStr) {
    const words = normStr.split(/[^a-zа-я0-9]+/).filter((w) => w.length >= 4);
    return words.map(buildWordTriSet);
  }

  function diceSimilarity(setA, setB) {
    if (!setA.size || !setB.size) return 0;
    let inter = 0;
    const smaller = setA.size <= setB.size ? setA : setB;
    const larger = setA.size <= setB.size ? setB : setA;
    smaller.forEach((g) => {
      if (larger.has(g)) inter++;
    });
    return (2 * inter) / (setA.size + setB.size);
  }

  function indexLocalItems(rawItems) {
    return (rawItems || []).map((it) => {
      const value = String(it.value != null ? it.value : it.code != null ? it.code : '');
      const label = String(it.label || value);
      const badge = String(it.badge != null ? it.badge : it.code != null ? it.code : '');
      const meta = String(it.meta != null ? it.meta : it.group != null ? it.group : '');
      const normVal = normText(value);
      const normBadge = normText(badge);
      const normLabel = normText(label);
      const normMeta = normText(meta);
      return {
        raw: it,
        value,
        label,
        badge,
        meta,
        switchHint: it.switchHint || '',
        disabled: Boolean(it.disabled),
        normVal,
        normBadge,
        normLabel,
        normMeta,
        normAll: normVal + ' ' + normBadge + ' ' + normLabel + ' ' + normMeta,
        wordTriSets: extractWordTriSets(normBadge + ' ' + normLabel),
      };
    });
  }

  function filterIndexedItems(indexed, rawQuery, maxFuzzy) {
    const qNorm = normText(rawQuery).trim();
    if (!qNorm) {
      return {
        tokens: [],
        rows: indexed.map((item) => ({ item, fuzzy: false, score: 0 })),
      };
    }
    const tokens = qNorm.split(/\s+/).filter(Boolean);
    const exactHits = [];
    for (let i = 0; i < indexed.length; i++) {
      const it = indexed[i];
      let ok = true;
      for (let j = 0; j < tokens.length; j++) {
        if (it.normAll.indexOf(tokens[j]) === -1) {
          ok = false;
          break;
        }
      }
      if (!ok) continue;
      let score = 0;
      if (it.normBadge === qNorm || it.normVal === qNorm) score += 260;
      else if (it.normBadge.startsWith(qNorm) || it.normVal.startsWith(qNorm)) score += 150;
      if (it.normLabel.startsWith(qNorm)) score += 120;
      for (let j = 0; j < tokens.length; j++) {
        const t = tokens[j];
        if (it.normLabel.indexOf('(' + t) !== -1) score += 90;
        if (
          it.normLabel.startsWith(t) ||
          it.normLabel.indexOf(' ' + t) !== -1 ||
          it.normLabel.indexOf('-' + t) !== -1
        ) {
          score += 45;
        } else if (it.normLabel.indexOf(t) !== -1) {
          score += 20;
        }
        if (it.normBadge.indexOf(t) !== -1) score += 35;
      }
      exactHits.push({ item: it, fuzzy: false, score });
    }
    if (exactHits.length > 0) {
      exactHits.sort((a, b) => b.score - a.score || a.item.label.localeCompare(b.item.label, 'ru'));
      return { tokens, rows: exactHits };
    }

    const fuzzyTokens = tokens.filter((t) => t.length >= 4);
    if (!fuzzyTokens.length) {
      return { tokens, rows: [] };
    }
    const qTriSets = fuzzyTokens.map(buildWordTriSet);
    const fuzzyHits = [];
    for (let i = 0; i < indexed.length; i++) {
      const it = indexed[i];
      if (!it.wordTriSets.length) continue;
      let sumSim = 0;
      for (let q = 0; q < qTriSets.length; q++) {
        let best = 0;
        for (let w = 0; w < it.wordTriSets.length; w++) {
          const s = diceSimilarity(qTriSets[q], it.wordTriSets[w]);
          if (s > best) best = s;
        }
        sumSim += best;
      }
      const avgSim = sumSim / qTriSets.length;
      if (avgSim >= 0.35) {
        fuzzyHits.push({ item: it, fuzzy: true, score: avgSim });
      }
    }
    fuzzyHits.sort((a, b) => b.score - a.score || a.item.label.localeCompare(b.item.label, 'ru'));
    return { tokens: [], rows: fuzzyHits.slice(0, maxFuzzy || 18) };
  }

  function appendHighlighted(container, rawText, tokens) {
    const text = String(rawText || '');
    if (!text || !tokens || !tokens.length) {
      container.appendChild(document.createTextNode(text));
      return;
    }
    const lowered = normText(text);
    if (lowered.length !== text.length) {
      container.appendChild(document.createTextNode(text));
      return;
    }
    const spans = [];
    for (let i = 0; i < tokens.length; i++) {
      const tok = tokens[i];
      if (!tok) continue;
      let pos = 0;
      while (pos < lowered.length) {
        const hit = lowered.indexOf(tok, pos);
        if (hit === -1) break;
        spans.push([hit, hit + tok.length]);
        pos = hit + Math.max(1, tok.length);
      }
    }
    if (!spans.length) {
      container.appendChild(document.createTextNode(text));
      return;
    }
    spans.sort((a, b) => a[0] - b[0] || b[1] - a[1]);
    const merged = [spans[0].slice()];
    for (let i = 1; i < spans.length; i++) {
      const cur = spans[i];
      const prev = merged[merged.length - 1];
      if (cur[0] <= prev[1]) {
        if (cur[1] > prev[1]) prev[1] = cur[1];
      } else {
        merged.push(cur.slice());
      }
    }
    let cursor = 0;
    for (let i = 0; i < merged.length; i++) {
      const s = merged[i][0];
      const e = merged[i][1];
      if (s > cursor) {
        container.appendChild(document.createTextNode(text.slice(cursor, s)));
      }
      const mark = document.createElement('mark');
      mark.className = 'gs2-hl';
      mark.textContent = text.slice(s, e);
      container.appendChild(mark);
      cursor = e;
    }
    if (cursor < text.length) {
      container.appendChild(document.createTextNode(text.slice(cursor)));
    }
  }

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach((k) => {
        const v = attrs[k];
        if (v === undefined || v === null) return;
        if (k === 'className') node.className = v;
        else node.setAttribute(k, String(v));
      });
    }
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function makeSearchSvg() {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('width', '14');
    svg.setAttribute('height', '14');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '2.1');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    const c = document.createElementNS(ns, 'circle');
    c.setAttribute('cx', '11');
    c.setAttribute('cy', '11');
    c.setAttribute('r', '7.5');
    const p = document.createElementNS(ns, 'path');
    p.setAttribute('d', 'm20 20-3.6-3.6');
    svg.appendChild(c);
    svg.appendChild(p);
    return svg;
  }

  function makeChevronSvg() {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('width', '13');
    svg.setAttribute('height', '13');
    svg.setAttribute('viewBox', '0 0 16 16');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.85');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    const p = document.createElementNS(ns, 'path');
    p.setAttribute('d', 'M4.25 6.25L8 10L11.75 6.25');
    svg.appendChild(p);
    return svg;
  }

  function positionDropdown(root, dropdown) {
    const rect = root.getBoundingClientRect();
    const spaceBelow = window.innerHeight - rect.bottom;
    const dropUp = spaceBelow < 290 && rect.top > 310;
    dropdown.classList.toggle('is-dropup', dropUp);
    const overRight = rect.left + Math.max(rect.width, 352) > window.innerWidth - 12;
    dropdown.classList.toggle('is-align-right', overRight && rect.right > 320);
  }

  /**
   * Core Select2 shell shared by select, catalog-input, and remote-input modes.
   */
  function createSelect2Shell(anchorEl, cfg) {
    uidSeq += 1;
    const listId = 'gs2-list-' + uidSeq;
    const root = el('div', {
      className: 'gs2' + (cfg.inline ? ' is-inline' : '') + (cfg.extraClass ? ' ' + cfg.extraClass : ''),
      'data-gs2-id': String(uidSeq),
    });
    const box = el('div', { className: 'gs2-box' });
    const trigger = el('button', {
      type: 'button',
      className: 'gs2-trigger',
      role: 'combobox',
      'aria-haspopup': 'listbox',
      'aria-expanded': 'false',
      'aria-controls': listId,
      'aria-label': cfg.ariaLabel || 'Выбор параметра',
    });
    const clearBtn = el(
      'button',
      {
        type: 'button',
        className: 'gs2-clear',
        title: cfg.clearTitle || 'Очистить выбор',
        'aria-label': cfg.clearTitle || 'Очистить выбор',
        hidden: '',
      },
      '×'
    );
    const chevron = el('span', { className: 'gs2-chevron', 'aria-hidden': 'true' });
    chevron.appendChild(makeChevronSvg());

    const dropdown = el('div', { className: 'gs2-dropdown', hidden: '' });
    const head = el('div', { className: 'gs2-head' });
    const searchIn = el('input', {
      type: 'text',
      className: 'gs2-search',
      placeholder: cfg.searchPlaceholder || 'Поиск по названию или коду…',
      autocomplete: 'off',
      spellcheck: 'false',
      'aria-label': cfg.searchPlaceholder || 'Поиск в списке',
    });
    const countEl = el('span', { className: 'gs2-count' });
    head.append(searchIn, countEl);
    const listEl = el('div', { className: 'gs2-list', id: listId, role: 'listbox' });
    dropdown.append(head, listEl);

    box.append(trigger, clearBtn, chevron);
    root.append(box, dropdown);

    anchorEl.classList.add('gs2-native-sr');
    anchorEl.setAttribute('tabindex', '-1');
    anchorEl.parentNode.insertBefore(root, anchorEl.nextSibling);

    // Clicking an associated <label for="..."> opens the combobox smoothly
    if (anchorEl.id) {
      const lbl = document.querySelector('label[for="' + CSS.escape(anchorEl.id) + '"]');
      if (lbl && !lbl.dataset.gs2Bound) {
        lbl.dataset.gs2Bound = '1';
        lbl.addEventListener('click', (ev) => {
          if (root.contains(ev.target)) return;
          ev.preventDefault();
          ctrl.open();
        });
      }
    }

    let isOpen = false;
    let activeIdx = -1;
    let selectableChoices = [];

    function renderTrigger(state) {
      trigger.textContent = '';
      const ico = el('span', { className: 'gs2-ico' });
      ico.appendChild(makeSearchSvg());
      trigger.appendChild(ico);

      if (state && state.hasValue) {
        root.classList.add('has-val');
        trigger.appendChild(el('span', { className: 'gs2-val' }, state.label || state.value));
        if (state.badge && state.badge !== state.label) {
          trigger.appendChild(el('span', { className: 'gs2-badge' }, state.badge));
        }
        trigger.title =
          (state.label || state.value) +
          (state.badge && state.badge !== state.label ? ' [' + state.badge + ']' : '') +
          (state.meta ? ' · ' + state.meta : '');
        clearBtn.hidden = !cfg.clearable;
      } else {
        root.classList.remove('has-val');
        trigger.appendChild(
          el('span', { className: 'gs2-placeholder' }, cfg.placeholder || 'Выберите значение…')
        );
        trigger.title = cfg.placeholder || 'Нажмите для поиска';
        clearBtn.hidden = true;
      }
      root.classList.toggle('is-disabled', Boolean(anchorEl.disabled));
    }

    function highlightActive(scrollIntoView) {
      const btns = listEl.querySelectorAll('.gs2-opt');
      btns.forEach((btn, idx) => {
        const on = idx === activeIdx;
        btn.classList.toggle('is-active', on);
        if (on && scrollIntoView) {
          btn.scrollIntoView({ block: 'nearest' });
        }
      });
    }

    function renderChoices(payload) {
      listEl.textContent = '';
      selectableChoices = [];
      countEl.textContent = payload.countText || '';

      const curVal = String(payload.currentValue || '');
      const tokens = payload.tokens || [];
      const entries = payload.entries || [];

      if (!entries.length) {
        const emptyBox = el('div', { className: 'gs2-empty' });
        emptyBox.appendChild(
          document.createTextNode(
            payload.emptyText || (searchIn.value.trim() ? 'Ничего не найдено по запросу «' + searchIn.value.trim() + '».' : 'Нет доступных вариантов.')
          )
        );
        if (payload.customAction) {
          const cBtn = el('button', { type: 'button', className: 'gs2-use-custom' }, payload.customAction.label);
          cBtn.addEventListener('click', (ev) => {
            ev.preventDefault();
            ev.stopPropagation();
            payload.customAction.onSelect();
          });
          emptyBox.appendChild(cBtn);
        }
        listEl.appendChild(emptyBox);
        activeIdx = -1;
        return;
      }

      let defaultIdx = 0;
      entries.forEach((entry) => {
        if (entry.isHeader) {
          listEl.appendChild(el('div', { className: 'gs2-section-hdr' }, entry.title));
          return;
        }
        const cIdx = selectableChoices.length;
        selectableChoices.push(entry);
        const isSelected = !entry.isCustom && String(entry.value) === curVal && (curVal !== '' || entry.isNone);
        if (isSelected && !searchIn.value.trim()) {
          defaultIdx = cIdx;
        }
        const optBtn = el('button', {
          type: 'button',
          role: 'option',
          'aria-selected': isSelected ? 'true' : 'false',
          className:
            'gs2-opt' +
            (entry.isNone ? ' is-none' : '') +
            (isSelected ? ' is-selected' : ''),
        });
        if (entry.disabled) {
          optBtn.disabled = true;
        }

        const mainLine = el('div', { className: 'gs2-opt-main' });
        const titleSpan = el('span', { className: 'gs2-opt-title' });
        if (isSelected) {
          titleSpan.appendChild(el('span', { className: 'gs2-check', 'aria-hidden': 'true' }, '✓'));
        }
        if (entry.isNone || entry.isCustom) {
          titleSpan.appendChild(document.createTextNode(entry.label));
        } else {
          appendHighlighted(titleSpan, entry.label, tokens);
        }
        mainLine.appendChild(titleSpan);

        if (entry.badge && entry.badge !== entry.label && !entry.isNone) {
          const bSpan = el('span', { className: 'gs2-badge' });
          appendHighlighted(bSpan, entry.badge, tokens);
          mainLine.appendChild(bSpan);
        }
        optBtn.appendChild(mainLine);

        if (entry.meta || entry.fuzzy || entry.switchHint) {
          const metaLine = el('div', { className: 'gs2-opt-meta' });
          if (entry.switchHint) {
            metaLine.appendChild(el('span', { className: 'gs2-switch-pill' }, entry.switchHint));
          }
          if (entry.meta) {
            const mSpan = el('span', { className: 'gs2-meta-pill' });
            appendHighlighted(mSpan, entry.meta, tokens);
            metaLine.appendChild(mSpan);
          }
          if (entry.fuzzy) {
            metaLine.appendChild(el('span', { className: 'gs2-fuzzy-pill' }, 'нечёткое совпадение'));
          }
          optBtn.appendChild(metaLine);
        }

        optBtn.addEventListener('mouseenter', () => {
          activeIdx = cIdx;
          highlightActive(false);
        });
        optBtn.addEventListener('click', (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          if (!entry.disabled) {
            cfg.onSelectChoice(entry);
          }
        });
        listEl.appendChild(optBtn);
      });

      activeIdx = selectableChoices.length ? defaultIdx : -1;
      highlightActive(true);
    }

    const ctrl = {
      root,
      searchIn,
      renderTrigger,
      renderChoices,
      isOpen: () => isOpen,
      open() {
        if (isOpen || anchorEl.disabled) return;
        closeCurrentPicker();
        isOpen = true;
        openCtrl = ctrl;
        root.classList.add('is-open');
        dropdown.hidden = false;
        trigger.setAttribute('aria-expanded', 'true');
        searchIn.value = '';
        positionDropdown(root, dropdown);
        cfg.onQueryChange('');
        requestAnimationFrame(() => searchIn.focus());
      },
      close(restoreFocus) {
        if (!isOpen) return;
        isOpen = false;
        if (openCtrl === ctrl) openCtrl = null;
        root.classList.remove('is-open');
        dropdown.hidden = true;
        dropdown.classList.remove('is-dropup', 'is-align-right');
        trigger.setAttribute('aria-expanded', 'false');
        if (restoreFocus) trigger.focus();
      },
    };

    trigger.addEventListener('click', (ev) => {
      ev.preventDefault();
      if (isOpen) ctrl.close(true);
      else ctrl.open();
    });

    trigger.addEventListener('keydown', (ev) => {
      if (ev.key === 'ArrowDown' || ev.key === 'Enter' || ev.key === ' ') {
        ev.preventDefault();
        ctrl.open();
      } else if ((ev.key === 'Backspace' || ev.key === 'Delete') && cfg.clearable) {
        ev.preventDefault();
        cfg.onClear();
      }
    });

    clearBtn.addEventListener('click', (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      cfg.onClear();
    });

    searchIn.addEventListener('input', () => {
      cfg.onQueryChange(searchIn.value);
    });

    searchIn.addEventListener('keydown', (ev) => {
      if (ev.key === 'ArrowDown') {
        ev.preventDefault();
        if (selectableChoices.length > 0) {
          activeIdx = (activeIdx + 1) % selectableChoices.length;
          highlightActive(true);
        }
      } else if (ev.key === 'ArrowUp') {
        ev.preventDefault();
        if (selectableChoices.length > 0) {
          activeIdx = (activeIdx - 1 + selectableChoices.length) % selectableChoices.length;
          highlightActive(true);
        }
      } else if (ev.key === 'Enter') {
        ev.preventDefault();
        if (activeIdx >= 0 && activeIdx < selectableChoices.length && !selectableChoices[activeIdx].disabled) {
          cfg.onSelectChoice(selectableChoices[activeIdx]);
        } else if (cfg.onEnterFallback) {
          cfg.onEnterFallback(searchIn.value.trim());
        }
      } else if (ev.key === 'Escape') {
        ev.preventDefault();
        ev.stopPropagation();
        ctrl.close(true);
      } else if (ev.key === 'Tab') {
        ctrl.close(false);
      }
    });

    return ctrl;
  }

  /**
   * Split trailing "(CODE-01)" from option text into { label, badge } when appropriate.
   */
  function splitOptionText(rawText) {
    const clean = String(rawText || '').trim();
    const m = clean.match(/^(.+?)\s+\(([A-Za-z0-9._:-]{2,40})\)$/);
    if (m) {
      return { label: m[1].trim(), badge: m[2].trim() };
    }
    return { label: clean, badge: '' };
  }

  const liveInstances = new WeakMap();

  function isDynamicTemplateControl(elNode) {
    if (!elNode) return true;
    const id = elNode.id || '';
    const name = elNode.name || '';
    if (id.includes('__prefix__') || name.includes('__prefix__')) return true;
    if (elNode.closest && elNode.closest('.empty-form')) return true;
    return false;
  }

  function resetClonedSelect2Artifact(elNode) {
    if (!elNode || liveInstances.has(elNode)) return;
    if (elNode.dataset && elNode.dataset.gs2Ready === '1') {
      delete elNode.dataset.gs2Ready;
    }
    elNode.classList.remove('gs2-native-sr');
    if (elNode.getAttribute('tabindex') === '-1') {
      elNode.removeAttribute('tabindex');
    }
    const next = elNode.nextElementSibling;
    if (next && next.classList && next.classList.contains('gs2') && next.hasAttribute('data-gs2-id')) {
      next.remove();
    }
    if (elNode.id) {
      const lbl = document.querySelector('label[for="' + CSS.escape(elNode.id) + '"]');
      if (lbl && lbl.dataset && lbl.dataset.gs2Bound) {
        delete lbl.dataset.gs2Bound;
      }
    }
  }

  /**
   * 1. Progressive enhancement for native <select>.
   */
  function enhanceSelect(selectEl, opts) {
    if (!selectEl || selectEl.multiple || isDynamicTemplateControl(selectEl)) return null;
    if (liveInstances.has(selectEl)) return liveInstances.get(selectEl);
    resetClonedSelect2Artifact(selectEl);
    selectEl.dataset.gs2Ready = '1';
    const options = opts || {};

    let emptyOptionText = '';
    let hasEmptyOption = false;
    let indexed = [];
    let byVal = new Map();

    function rebuildIndex() {
      emptyOptionText = '';
      hasEmptyOption = false;
      const raw = [];
      Array.from(selectEl.options).forEach((opt) => {
        if (opt.value === '') {
          hasEmptyOption = true;
          emptyOptionText = (opt.textContent || '').trim();
          return;
        }
        const parsed = splitOptionText(opt.textContent || '');
        const grp = opt.parentElement && opt.parentElement.tagName === 'OPTGROUP' ? opt.parentElement.label : '';
        raw.push({
          value: opt.value,
          label: parsed.label,
          badge: parsed.badge,
          meta: grp || '',
          disabled: opt.disabled,
        });
      });
      indexed = indexLocalItems(raw);
      byVal = new Map(indexed.map((it) => [it.value, it]));
    }

    rebuildIndex();

    const shell = createSelect2Shell(selectEl, {
      inline: Boolean(options.inline),
      extraClass: options.extraClass || '',
      ariaLabel:
        options.ariaLabel ||
        selectEl.getAttribute('aria-label') ||
        (selectEl.id && document.querySelector('label[for="' + CSS.escape(selectEl.id) + '"]')?.textContent) ||
        'Выбор из списка',
      placeholder: options.placeholder || emptyOptionText || 'Выберите из списка…',
      searchPlaceholder: options.searchPlaceholder || 'Поиск в списке…',
      clearTitle: options.clearTitle || (emptyOptionText ? 'Сбросить: ' + emptyOptionText : 'Сбросить выбор'),
      clearable: options.clearable != null ? Boolean(options.clearable) : hasEmptyOption,
      onSelectChoice(entry) {
        if (selectEl.value !== entry.value) {
          selectEl.value = entry.value;
          selectEl.dispatchEvent(new Event('input', { bubbles: true }));
          selectEl.dispatchEvent(new Event('change', { bubbles: true }));
        }
        syncTrigger();
        shell.close(true);
      },
      onClear() {
        if (!hasEmptyOption) return;
        if (selectEl.value !== '') {
          selectEl.value = '';
          selectEl.dispatchEvent(new Event('input', { bubbles: true }));
          selectEl.dispatchEvent(new Event('change', { bubbles: true }));
        }
        syncTrigger();
      },
      onQueryChange(q) {
        const res = filterIndexedItems(indexed, q, 20);
        const qTrim = q.trim();
        const entries = [];
        if (!qTrim && hasEmptyOption) {
          entries.push({
            value: '',
            label: emptyOptionText || '— Все / не выбрано —',
            isNone: true,
          });
        }
        res.rows.forEach((r) => {
          entries.push({
            value: r.item.value,
            label: r.item.label,
            badge: r.item.badge,
            meta: r.item.meta,
            disabled: r.item.disabled,
            fuzzy: r.fuzzy,
          });
        });
        shell.renderChoices({
          currentValue: selectEl.value,
          tokens: res.tokens,
          countText: qTrim ? res.rows.length + ' из ' + indexed.length : String(indexed.length),
          entries,
        });
      },
    });

    function syncTrigger() {
      const val = selectEl.value;
      if (!val && hasEmptyOption) {
        shell.renderTrigger({ hasValue: false });
        return;
      }
      const found = byVal.get(val);
      if (found) {
        shell.renderTrigger({
          hasValue: true,
          value: found.value,
          label: found.label,
          badge: found.badge,
          meta: found.meta,
        });
      } else if (val) {
        shell.renderTrigger({ hasValue: true, value: val, label: val });
      } else {
        shell.renderTrigger({ hasValue: false });
      }
    }

    selectEl.addEventListener('change', syncTrigger);
    const mo = new MutationObserver(() => {
      rebuildIndex();
      syncTrigger();
    });
    mo.observe(selectEl, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled'] });

    syncTrigger();
    const api = {
      refresh() {
        rebuildIndex();
        syncTrigger();
      },
      shell,
    };
    liveInstances.set(selectEl, api);
    return api;
  }

  /**
   * 2. Select2 combobox over <input type="text"> backed by a dynamic catalog.
   */
  function enhanceCatalogInput(inputEl, opts) {
    if (!inputEl || isDynamicTemplateControl(inputEl)) return null;
    if (liveInstances.has(inputEl)) return liveInstances.get(inputEl);
    resetClonedSelect2Artifact(inputEl);
    inputEl.dataset.gs2Ready = '1';
    const options = opts || {};

    let primaryIndexed = [];
    let secondaryIndexed = [];
    let byCode = new Map();

    function setCatalog(primaryItems, secondaryItems) {
      primaryIndexed = indexLocalItems(primaryItems || []);
      secondaryIndexed = indexLocalItems(secondaryItems || []);
      byCode = new Map();
      secondaryIndexed.forEach((it) => byCode.set(it.value, it));
      primaryIndexed.forEach((it) => byCode.set(it.value, it));
      syncTrigger();
      if (shell.isOpen()) {
        renderForQuery(shell.searchIn.value);
      }
    }

    function applyValue(nextVal, pickedItem) {
      const clean = String(nextVal || '').trim();
      const changed = inputEl.value !== clean;
      inputEl.value = clean;
      if (changed) {
        inputEl.dispatchEvent(new Event('input', { bubbles: true }));
        inputEl.dispatchEvent(new Event('change', { bubbles: true }));
      }
      if (options.onPick) {
        options.onPick(clean, pickedItem ? pickedItem.raw : null);
      }
      syncTrigger();
      shell.close(true);
    }

    function renderForQuery(q) {
      const qTrim = q.trim();
      const priRes = filterIndexedItems(primaryIndexed, q, 20);
      const secRes = qTrim && secondaryIndexed.length ? filterIndexedItems(secondaryIndexed, q, 8) : { rows: [] };
      const entries = [];

      if (!qTrim && options.emptyResetLabel !== false) {
        entries.push({
          value: '',
          label: options.emptyResetLabel || '— Не выбрано —',
          isNone: true,
        });
      }

      priRes.rows.slice(0, 80).forEach((r) => {
        entries.push({
          value: r.item.value,
          label: r.item.label,
          badge: r.item.badge,
          meta: r.item.meta,
          fuzzy: r.fuzzy,
          itemRef: r.item,
        });
      });

      if (secRes.rows.length > 0) {
        if (options.secondarySectionTitle) {
          entries.push({ isHeader: true, title: options.secondarySectionTitle });
        }
        secRes.rows.slice(0, 12).forEach((r) => {
          entries.push({
            value: r.item.value,
            label: r.item.label,
            badge: r.item.badge,
            meta: r.item.meta,
            switchHint: r.item.switchHint,
            fuzzy: r.fuzzy,
            itemRef: r.item,
          });
        });
      }

      if (qTrim && options.allowCustomValue && !byCode.has(qTrim)) {
        entries.push({
          value: qTrim,
          label: (options.formatCustomLabel ? options.formatCustomLabel(qTrim) : '+ Использовать значение «' + qTrim + '»'),
          isCustom: true,
        });
      }

      const totalCount = primaryIndexed.length;
      const countText = qTrim ? priRes.rows.length + ' из ' + totalCount : String(totalCount);
      shell.renderChoices({
        currentValue: inputEl.value.trim(),
        tokens: priRes.tokens,
        countText,
        entries,
        customAction:
          qTrim && options.allowCustomValue
            ? {
                label: options.formatCustomLabel
                  ? options.formatCustomLabel(qTrim)
                  : '+ Использовать «' + qTrim + '»',
                onSelect: () => applyValue(qTrim, null),
              }
            : null,
      });
    }

    const shell = createSelect2Shell(inputEl, {
      inline: Boolean(options.inline),
      extraClass: options.extraClass || '',
      ariaLabel: options.ariaLabel || inputEl.getAttribute('aria-label') || 'Выбор из справочника',
      placeholder: options.placeholder || inputEl.getAttribute('placeholder') || 'Найти в справочнике…',
      searchPlaceholder: options.searchPlaceholder || 'Поиск по названию или коду…',
      clearTitle: options.clearTitle || 'Очистить выбранное значение',
      clearable: options.clearable !== false,
      onSelectChoice(entry) {
        applyValue(entry.value, entry.itemRef || null);
      },
      onClear() {
        const had = Boolean(inputEl.value);
        inputEl.value = '';
        if (had) {
          inputEl.dispatchEvent(new Event('input', { bubbles: true }));
          inputEl.dispatchEvent(new Event('change', { bubbles: true }));
        }
        if (options.onClear) options.onClear();
        syncTrigger();
      },
      onQueryChange: renderForQuery,
      onEnterFallback(qTrim) {
        if (qTrim && options.allowCustomValue) {
          applyValue(qTrim, null);
        }
      },
    });

    function syncTrigger() {
      const val = inputEl.value.trim();
      if (!val) {
        shell.renderTrigger({ hasValue: false });
        return;
      }
      const found = byCode.get(val);
      if (found) {
        shell.renderTrigger({
          hasValue: true,
          value: found.value,
          label: found.label,
          badge: found.badge,
          meta: found.meta,
        });
      } else {
        shell.renderTrigger({
          hasValue: true,
          value: val,
          label: val,
          badge: options.rawValueAsBadge ? val : '',
        });
      }
    }

    inputEl.addEventListener('input', syncTrigger);
    inputEl.addEventListener('change', syncTrigger);

    setCatalog(options.items || [], options.secondaryItems || []);
    const api = {
      setCatalog,
      syncTrigger,
      shell,
    };
    liveInstances.set(inputEl, api);
    return api;
  }

  /**
   * 3. Remote Select2 combobox over <input type="text"> (e.g. 3,829+ HPO concepts).
   */
  function enhanceRemoteInput(inputEl, opts) {
    if (!inputEl || isDynamicTemplateControl(inputEl)) return null;
    if (liveInstances.has(inputEl)) return liveInstances.get(inputEl);
    resetClonedSelect2Artifact(inputEl);
    inputEl.dataset.gs2Ready = '1';
    const options = opts || {};

    const resolvedMeta = new Map();
    const queryCache = new Map();
    let debounceTimer = null;
    let activeAbort = null;
    let lastKnownTotal = 0;

    function rememberItem(it) {
      if (it && it.code) {
        resolvedMeta.set(String(it.code), {
          code: String(it.code),
          label: String(it.label || it.code),
          meta: String(it.meta || ''),
        });
      }
    }

    function applyValue(nextCode, itemObj) {
      const clean = String(nextCode || '').trim();
      if (itemObj) rememberItem(itemObj);
      const changed = inputEl.value !== clean;
      inputEl.value = clean;
      if (changed) {
        inputEl.dispatchEvent(new Event('input', { bubbles: true }));
        inputEl.dispatchEvent(new Event('change', { bubbles: true }));
      }
      if (clean && options.onPick) {
        options.onPick(clean, itemObj || resolvedMeta.get(clean) || null);
      } else if (!clean && options.onClear) {
        options.onClear();
      }
      syncTrigger();
      shell.close(true);
    }

    async function loadAndRender(rawQuery) {
      const qTrim = rawQuery.trim();
      const ctxKey = (options.getContextKey ? options.getContextKey() : '') + '::' + qTrim.toLowerCase();
      if (queryCache.has(ctxKey)) {
        paintRemoteResult(qTrim, queryCache.get(ctxKey));
        return;
      }
      if (activeAbort) activeAbort.abort();
      const controller = new AbortController();
      activeAbort = controller;

      shell.renderChoices({
        currentValue: inputEl.value.trim(),
        countText: 'поиск…',
        entries: [],
        emptyText: 'Загрузка вариантов из справочника…',
      });

      try {
        const data = await options.fetchItems(qTrim, controller.signal);
        if (controller.signal.aborted) return;
        if (data && typeof data.total === 'number') {
          lastKnownTotal = data.total;
        }
        (data.items || []).forEach(rememberItem);
        if (data.resolved) rememberItem(data.resolved);
        queryCache.set(ctxKey, data);
        if (queryCache.size > 80) {
          const firstKey = queryCache.keys().next().value;
          queryCache.delete(firstKey);
        }
        paintRemoteResult(qTrim, data);
      } catch (err) {
        if (err && err.name === 'AbortError') return;
        shell.renderChoices({
          currentValue: inputEl.value.trim(),
          countText: '',
          entries: [],
          emptyText: 'Не удалось загрузить справочник.',
        });
      }
    }

    function paintRemoteResult(qTrim, data) {
      const items = (data && data.items) || [];
      const total = typeof data.total === 'number' ? data.total : lastKnownTotal;
      const tokens = normText(qTrim).split(/\s+/).filter(Boolean);
      const entries = [];

      if (!qTrim && options.emptyResetLabel !== false) {
        entries.push({
          value: '',
          label: options.emptyResetLabel || '— Без фильтра —',
          isNone: true,
        });
      }

      items.forEach((it) => {
        entries.push({
          value: it.code,
          label: it.label || it.code,
          badge: it.code,
          meta: it.meta || '',
          fuzzy: Boolean(it.fuzzy),
          rawItem: it,
        });
      });

      const normCustom = options.normalizeCustomCode ? options.normalizeCustomCode(qTrim) : '';
      if (normCustom && !items.some((it) => it.code === normCustom)) {
        entries.push({
          value: normCustom,
          label: '+ Использовать код ' + normCustom,
          badge: normCustom,
          isCustom: true,
        });
      }

      shell.renderChoices({
        currentValue: inputEl.value.trim(),
        tokens,
        countText: total ? (qTrim ? items.length + ' из ' + total : 'топ ' + items.length + ' из ' + total) : String(items.length),
        entries,
        customAction: normCustom
          ? {
              label: '+ Использовать код ' + normCustom,
              onSelect: () => applyValue(normCustom, null),
            }
          : null,
      });
    }

    const shell = createSelect2Shell(inputEl, {
      inline: Boolean(options.inline),
      extraClass: options.extraClass || '',
      ariaLabel: options.ariaLabel || inputEl.getAttribute('aria-label') || 'Поиск в онтологии',
      placeholder: options.placeholder || 'Найти признак (название RU / EN или код)…',
      searchPlaceholder: options.searchPlaceholder || 'Введите название (RU / EN) или код…',
      clearTitle: options.clearTitle || 'Очистить выбранный код',
      clearable: options.clearable !== false,
      onSelectChoice(entry) {
        applyValue(entry.value, entry.rawItem || null);
      },
      onClear() {
        applyValue('', null);
      },
      onQueryChange(q) {
        clearTimeout(debounceTimer);
        if (!q.trim()) {
          loadAndRender('');
        } else {
          debounceTimer = setTimeout(() => loadAndRender(q), 150);
        }
      },
      onEnterFallback(qTrim) {
        const normCustom = options.normalizeCustomCode ? options.normalizeCustomCode(qTrim) : '';
        if (normCustom) {
          applyValue(normCustom, null);
        }
      },
    });

    async function hydrateCurrentCode() {
      const code = inputEl.value.trim();
      if (!code || resolvedMeta.has(code) || !options.resolveCode) return;
      try {
        const info = await options.resolveCode(code);
        if (info && info.code) {
          rememberItem(info);
          if (inputEl.value.trim() === code) {
            syncTrigger();
          }
        }
      } catch (_) {
        // ignore network errors during background label hydration
      }
    }

    function syncTrigger() {
      const code = inputEl.value.trim();
      if (!code) {
        shell.renderTrigger({ hasValue: false });
        return;
      }
      const meta = resolvedMeta.get(code);
      if (meta) {
        shell.renderTrigger({
          hasValue: true,
          value: code,
          label: meta.label,
          badge: meta.code,
          meta: meta.meta,
        });
      } else {
        shell.renderTrigger({
          hasValue: true,
          value: code,
          label: code,
          badge: '',
        });
        hydrateCurrentCode();
      }
    }

    inputEl.addEventListener('input', syncTrigger);
    inputEl.addEventListener('change', syncTrigger);

    syncTrigger();
    const api = {
      clearCache() {
        queryCache.clear();
        resolvedMeta.clear();
        syncTrigger();
      },
      syncTrigger,
      shell,
    };
    liveInstances.set(inputEl, api);
    return api;
  }

  function autoEnhanceMarkedSelects(rootNode) {
    const scope = rootNode || document;
    scope.querySelectorAll('select[data-gs2-select]').forEach((sel) => {
      if (isDynamicTemplateControl(sel)) return;
      enhanceSelect(sel, {
        placeholder: sel.getAttribute('data-gs2-placeholder') || undefined,
        searchPlaceholder: sel.getAttribute('data-gs2-search-placeholder') || undefined,
        inline: sel.getAttribute('data-gs2-inline') === '1',
      });
    });
  }

  window.GoGenSelect2 = {
    enhanceSelect,
    enhanceCatalogInput,
    enhanceRemoteInput,
    autoEnhanceMarkedSelects,
    isDynamicTemplateControl,
  };

  function bindDynamicFormsetAdded() {
    document.addEventListener('formset:added', (ev) => {
      const row = (ev && ev.detail && ev.detail.row) || (ev && ev.target);
      if (row && row.querySelectorAll) {
        autoEnhanceMarkedSelects(row);
        if (typeof window.initEdwAdminSelect2 === 'function') {
          window.initEdwAdminSelect2(row);
        }
      }
    });
    if (window.django && window.django.jQuery) {
      window.django.jQuery(document).on('formset:added', function (_ev, $row) {
        const row = $row && $row[0] ? $row[0] : null;
        if (row && row.querySelectorAll) {
          autoEnhanceMarkedSelects(row);
          if (typeof window.initEdwAdminSelect2 === 'function') {
            window.initEdwAdminSelect2(row);
          }
        }
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      autoEnhanceMarkedSelects(document);
      bindDynamicFormsetAdded();
    });
  } else {
    autoEnhanceMarkedSelects(document);
    bindDynamicFormsetAdded();
  }
})();


/* ==========================================================================
   Auto-enhance EDW Admin <select> controls (DataMart, Bulk Actions, Filters)
   ========================================================================== */
(function () {
  'use strict';

  function initEdwAdminSelect2(scopeRoot) {
    const S2 = window.GoGenSelect2;
    if (!S2) return;
    window.EdwSelect2 = S2;

    const EXPLICIT_SELECTORS = [
      '#datamart-admin-form select#id_parent_id',
      '#datamart-admin-form select#id_ordering',
      '#edw-bulk-action-form select#id_term_id',
      '#entity-relation-filter select#ef-rel-term',
    ];
    EXPLICIT_SELECTORS.forEach((selQuery) => {
      (scopeRoot || document).querySelectorAll(selQuery).forEach((sel) => {
        if (S2.isDynamicTemplateControl && S2.isDynamicTemplateControl(sel)) return;
        if (sel.options && sel.options.length >= 4) {
          S2.enhanceSelect(sel, {
            searchPlaceholder: 'Быстрый поиск по списку…',
          });
        }
      });
    });

    const contentRoot = scopeRoot || document.getElementById('content') || document.body;
    if (!contentRoot || !contentRoot.querySelectorAll) return;
    contentRoot.querySelectorAll('select').forEach((sel) => {
      if (
        sel.multiple ||
        sel.size > 1 ||
        sel.name === 'action' ||
        sel.hasAttribute('data-gs2-skip') ||
        (S2.isDynamicTemplateControl && S2.isDynamicTemplateControl(sel))
      ) {
        return;
      }
      if (sel.options && sel.options.length >= 8) {
        S2.enhanceSelect(sel, {
          searchPlaceholder: 'Быстрый поиск по списку…',
        });
      }
    });
  }

  window.initEdwAdminSelect2 = initEdwAdminSelect2;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => initEdwAdminSelect2());
  } else {
    initEdwAdminSelect2();
  }
})();
