import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';

const PALETTE = [
  '#0f766e', '#2563eb', '#d97706', '#7c3aed', '#dc2626',
  '#059669', '#db2777', '#4f46e5', '#ca8a04', '#0891b2',
];

let currentData = null;
let activeMode = 'auto';
let selectedSimIndex = 0;
let hostCaps = {};

const app = new App({ name: 'EDW Analytics', version: '0.2.0' }, {});

function esc(val) {
  return String(val ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function fmtNum(n) {
  const v = Number(n || 0);
  return Number.isFinite(v) ? v.toLocaleString('ru-RU') : String(n ?? '');
}

function pickDefaultMode(data) {
  if (!data) return 'bar';
  const pref = data.chart_type;
  if (pref && pref !== 'auto') return pref;
  if (data.view_kind === 'timeline') return 'stacked';
  if (data.view_kind === 'profile') return 'bar';
  if (data.view_kind === 'similar') return 'similar';
  const cols = data.cols || [];
  const rows = data.rows || [];
  const colAxisSlug = (data.cols_axis && data.cols_axis.slug) || '';
  if (cols.length >= 3 && (colAxisSlug.includes('year') || colAxisSlug.includes('month') || colAxisSlug.includes('date'))) {
    return rows.length <= 8 ? 'line' : 'heatmap';
  }
  if (cols.length > 0 && rows.length > 6 && cols.length > 5) {
    return 'heatmap';
  }
  return 'bar';
}

function renderLoading(args) {
  const root = document.getElementById('app');
  if (!root) return;
  const target = (args && (args.title || args.data_mart || args.rows || args.query)) || 'витрина EDW';
  root.innerHTML = `
    <div class="card">
      <div class="loading-row">
        <span class="spinner"></span>
        <span>Загрузка аналитического среза (${esc(target)})…</span>
      </div>
    </div>
  `;
}

function renderTelemetryBar(tel) {
  if (!tel) return '';
  const bits = [];
  if (tel.tokens_saved > 0) {
    bits.push(`<strong>−${esc(tel.savings_pct)}% токенов</strong> (~${fmtNum(tel.tokens_saved)} сэкономлено)`);
  }
  if (tel.equivalent_rest_calls > 1) {
    bits.push(`запросы <strong>${fmtNum(tel.equivalent_rest_calls)} → 1</strong>`);
  }
  if (tel.expanded_terms_count > 0) {
    bits.push(`онтология <strong>${fmtNum(tel.input_concepts_count || 1)} → ${fmtNum(tel.expanded_terms_count)}</strong> узлов`);
  }
  if (tel.entities_aggregated > 0) {
    bits.push(`обработано на сервере: <strong>${fmtNum(tel.entities_aggregated)}</strong> (0 ПДн в LLM)`);
  }
  if (!bits.length) return '';
  return `<div class="telemetry-bar">🧬 <span>Graft для EDW:</span> ${bits.join(' · ')}</div>`;
}

function renderLineOrBarSvg(data, mode) {
  const rows = data.rows || [];
  const cols = data.cols || [];
  const rowTotals = data.row_totals || [];
  const matrix = data.matrix || [];
  const is2D = cols.length > 0;

  if (!rows.length) {
    return `<div class="empty-box">Нет непустых корзин для выбранного среза.</div>`;
  }

  // 1D Horizontal bar chart
  if (!is2D) {
    const maxVal = Math.max(1, ...rowTotals);
    const barH = 26;
    const gap = 8;
    const leftW = 230;
    const rightPad = 70;
    const width = 760;
    const plotW = width - leftW - rightPad;
    const height = Math.max(120, rows.length * (barH + gap) + 28);
    let bars = '';
    rows.forEach((r, idx) => {
      const val = Number(rowTotals[idx] || 0);
      const w = Math.max(val > 0 ? 3 : 0, Math.round((val / maxVal) * plotW));
      const y = 14 + idx * (barH + gap);
      const label = String(r.name || r.slug || '').slice(0, 34);
      const color = PALETTE[idx % PALETTE.length];
      bars += `
        <g>
          <title>${esc(r.name)} (${esc(r.path)}): ${fmtNum(val)}</title>
          <text x="${leftW - 10}" y="${y + 17}" text-anchor="end" class="svg-label">${esc(label)}</text>
          <rect x="${leftW}" y="${y + 2}" width="${w}" height="${barH - 4}" rx="4" fill="${color}" opacity="0.88"/>
          <text x="${leftW + w + 8}" y="${y + 17}" class="svg-val">${fmtNum(val)}</text>
        </g>
      `;
    });
    return `<div class="svg-wrap"><svg viewBox="0 0 ${width} ${height}" class="chart-svg">${bars}</svg></div>`;
  }

  // 2D chart: X = cols, Series = top 8 rows
  const seriesRows = rows.slice(0, 8);
  const width = 780;
  const height = 340;
  const padL = 52;
  const padR = 20;
  const padT = 22;
  const padB = cols.length > 8 ? 78 : 48;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  let maxY = 1;
  if (mode === 'stacked') {
    for (let c = 0; c < cols.length; c++) {
      let colSum = 0;
      for (let r = 0; r < seriesRows.length; r++) {
        colSum += Number((matrix[r] && matrix[r][c]) || 0);
      }
      if (colSum > maxY) maxY = colSum;
    }
  } else {
    for (let r = 0; r < seriesRows.length; r++) {
      for (let c = 0; c < cols.length; c++) {
        const v = Number((matrix[r] && matrix[r][c]) || 0);
        if (v > maxY) maxY = v;
      }
    }
  }

  let grid = '';
  for (let i = 0; i <= 4; i++) {
    const yVal = Math.round((maxY * i) / 4);
    const y = padT + plotH - (i / 4) * plotH;
    grid += `
      <line x1="${padL}" y1="${y}" x2="${width - padR}" y2="${y}" class="svg-grid"/>
      <text x="${padL - 8}" y="${y + 4}" text-anchor="end" class="svg-axis">${fmtNum(yVal)}</text>
    `;
  }

  const stepX = plotW / Math.max(1, cols.length);
  let xLabels = '';
  cols.forEach((col, cIdx) => {
    const cx = padL + stepX * cIdx + stepX / 2;
    const lbl = String(col.name || col.slug || '').slice(0, 14);
    if (cols.length > 8) {
      xLabels += `<text x="${cx}" y="${padT + plotH + 16}" transform="rotate(35 ${cx} ${padT + plotH + 16})" class="svg-axis">${esc(lbl)}</text>`;
    } else {
      xLabels += `<text x="${cx}" y="${padT + plotH + 20}" text-anchor="middle" class="svg-axis">${esc(lbl)}</text>`;
    }
  });

  let marks = '';
  if (mode === 'line') {
    seriesRows.forEach((row, rIdx) => {
      const color = PALETTE[rIdx % PALETTE.length];
      const pts = [];
      let circles = '';
      cols.forEach((col, cIdx) => {
        const v = Number((matrix[rIdx] && matrix[rIdx][cIdx]) || 0);
        const cx = padL + stepX * cIdx + stepX / 2;
        const cy = padT + plotH - (v / maxY) * plotH;
        pts.push(`${cx.toFixed(1)},${cy.toFixed(1)}`);
        circles += `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="3.8" fill="${color}"><title>${esc(row.name)} · ${esc(col.name)}: ${fmtNum(v)}</title></circle>`;
      });
      marks += `<polyline fill="none" stroke="${color}" stroke-width="2.4" points="${pts.join(' ')}"/>${circles}`;
    });
  } else if (mode === 'stacked') {
    const barW = Math.min(44, Math.max(8, stepX * 0.64));
    cols.forEach((col, cIdx) => {
      let accH = 0;
      const x = padL + stepX * cIdx + (stepX - barW) / 2;
      seriesRows.forEach((row, rIdx) => {
        const v = Number((matrix[rIdx] && matrix[rIdx][cIdx]) || 0);
        if (v <= 0) return;
        const h = (v / maxY) * plotH;
        const y = padT + plotH - accH - h;
        accH += h;
        const color = PALETTE[rIdx % PALETTE.length];
        marks += `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(1.5, h).toFixed(1)}" fill="${color}" opacity="0.9"><title>${esc(row.name)} · ${esc(col.name)}: ${fmtNum(v)}</title></rect>`;
      });
    });
  } else {
    const groupW = stepX * 0.78;
    const singleW = Math.max(3, groupW / Math.max(1, seriesRows.length));
    cols.forEach((col, cIdx) => {
      const gx = padL + stepX * cIdx + (stepX - groupW) / 2;
      seriesRows.forEach((row, rIdx) => {
        const v = Number((matrix[rIdx] && matrix[rIdx][cIdx]) || 0);
        const h = (v / maxY) * plotH;
        const x = gx + rIdx * singleW;
        const y = padT + plotH - h;
        const color = PALETTE[rIdx % PALETTE.length];
        marks += `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${Math.max(2, singleW - 1).toFixed(1)}" height="${Math.max(v > 0 ? 2 : 0, h).toFixed(1)}" rx="2" fill="${color}" opacity="0.88"><title>${esc(row.name)} · ${esc(col.name)}: ${fmtNum(v)}</title></rect>`;
      });
    });
  }

  const legend = seriesRows
    .map(
      (r, idx) =>
        `<span class="legend-item"><i style="background:${PALETTE[idx % PALETTE.length]}"></i>${esc(r.name)} (${fmtNum(rowTotals[idx] || 0)})</span>`
    )
    .join('');

  return `
    <div class="legend-bar">${legend}</div>
    <div class="svg-wrap"><svg viewBox="0 0 ${width} ${height}" class="chart-svg">${grid}${xLabels}${marks}</svg></div>
  `;
}

function renderHeatmap(data) {
  const rows = data.rows || [];
  const cols = data.cols || [];
  const matrix = data.matrix || [];
  const rowTotals = data.row_totals || [];
  if (!cols.length) return renderTable(data);

  let maxCell = 1;
  matrix.forEach((r) => r.forEach((v) => { if (v > maxCell) maxCell = v; }));

  let thead = `<tr><th>${esc((data.rows_axis && data.rows_axis.name) || 'Группа')}</th>`;
  cols.forEach((c) => { thead += `<th class="num">${esc(c.name)}</th>`; });
  thead += `<th class="num">Уник.</th></tr>`;

  let tbody = '';
  rows.forEach((r, rIdx) => {
    tbody += `<tr><td class="row-name" title="${esc(r.path)}">${esc(r.name)}</td>`;
    cols.forEach((c, cIdx) => {
      const v = Number((matrix[rIdx] && matrix[rIdx][cIdx]) || 0);
      const alpha = v > 0 ? (0.12 + 0.72 * (v / maxCell)).toFixed(2) : '0';
      const style = v > 0 ? `style="background: rgba(15, 118, 110, ${alpha}); font-weight:600;"` : '';
      tbody += `<td class="num" ${style}>${v > 0 ? fmtNum(v) : '·'}</td>`;
    });
    tbody += `<td class="num total-col">${fmtNum(rowTotals[rIdx] || 0)}</td></tr>`;
  });

  return `<div class="table-scroll"><table class="data-table heatmap-table"><thead>${thead}</thead><tbody>${tbody}</tbody></table></div>`;
}

function renderTable(data) {
  const rows = data.rows || [];
  const cols = data.cols || [];
  const matrix = data.matrix || [];
  const rowTotals = data.row_totals || [];
  const colTotals = data.col_totals || [];

  if (!cols.length) {
    let tbody = '';
    rows.forEach((r, idx) => {
      tbody += `<tr><td>${esc(r.name)}</td><td><code>${esc(r.path)}</code></td><td class="num total-col">${fmtNum(rowTotals[idx] || 0)}</td></tr>`;
    });
    return `
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>${esc((data.rows_axis && data.rows_axis.name) || 'Корзина')}</th><th>Путь EDW</th><th class="num">Объектов</th></tr></thead>
          <tbody>${tbody}</tbody>
        </table>
      </div>
    `;
  }

  let thead = `<tr><th>${esc((data.rows_axis && data.rows_axis.name) || 'Строка')}</th>`;
  cols.forEach((c) => { thead += `<th class="num">${esc(c.name)}</th>`; });
  thead += `<th class="num">Всего (уник.)</th></tr>`;

  let tbody = '';
  rows.forEach((r, rIdx) => {
    tbody += `<tr><td class="row-name">${esc(r.name)}</td>`;
    cols.forEach((_, cIdx) => {
      tbody += `<td class="num">${fmtNum((matrix[rIdx] && matrix[rIdx][cIdx]) || 0)}</td>`;
    });
    tbody += `<td class="num total-col">${fmtNum(rowTotals[rIdx] || 0)}</td></tr>`;
  });
  if (colTotals.length) {
    tbody += `<tr class="tfoot-row"><td><strong>Итого (уник.)</strong></td>`;
    colTotals.forEach((v) => { tbody += `<td class="num"><strong>${fmtNum(v)}</strong></td>`; });
    tbody += `<td class="num total-col"><strong>${fmtNum(data.total_distinct_entities || 0)}</strong></td></tr>`;
  }
  return `<div class="table-scroll"><table class="data-table"><thead>${thead}</thead><tbody>${tbody}</tbody></table></div>`;
}

function renderProfileView(data) {
  if (data.comparison && Array.isArray(data.comparison)) {
    const items = data.comparison.slice(0, 25);
    if (!items.length) {
      return `<div class="empty-box">Нет признаков, прошедших фильтр min_support для сравнения когорт.</div>`;
    }
    let rowsHtml = '';
    items.forEach((it) => {
      const pA = Number(it.freq_a_pct || 0);
      const pB = Number(it.freq_b_pct || 0);
      const sig = it.fdr_q !== null && it.fdr_q !== undefined && Number(it.fdr_q) < 0.05;
      rowsHtml += `
        <tr>
          <td><strong>${esc(it.label)}</strong> <code>${esc(it.concept_code)}</code></td>
          <td class="num">${fmtNum(it.count_a)} (${pA.toFixed(1)}%)</td>
          <td class="num">${fmtNum(it.count_b)} (${pB.toFixed(1)}%)</td>
          <td>
            <div class="dual-bar">
              <span class="bar-a" style="width:${Math.min(100, pA)}%" title="Когорта A: ${pA.toFixed(1)}%"></span>
              <span class="bar-b" style="width:${Math.min(100, pB)}%" title="Когорта B: ${pB.toFixed(1)}%"></span>
            </div>
          </td>
          <td class="num">${it.odds_ratio != null ? Number(it.odds_ratio).toFixed(2) : '—'}</td>
          <td class="num">${sig ? `<span class="badge-sig">q=${Number(it.fdr_q).toFixed(3)}</span>` : (it.fdr_q != null ? Number(it.fdr_q).toFixed(3) : '—')}</td>
        </tr>
      `;
    });
    return `
      <div class="meta-pills">
        <span class="pill">Когорта A: <strong>${fmtNum(data.reviewed_patients_a)}</strong> проверенных пациентов</span>
        <span class="pill">Когорта B: <strong>${fmtNum(data.reviewed_patients_b)}</strong> проверенных пациентов</span>
        <span class="pill">Пересечение исключено: <strong>${fmtNum(data.overlap_patients_excluded || 0)}</strong></span>
      </div>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>Признак HPO</th><th class="num">Когорта A</th><th class="num">Когорта B</th><th>Доли A / B</th><th class="num">OR</th><th class="num">BH-FDR q</th></tr></thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    `;
  }

  const present = data.present_findings || [];
  const absent = data.absent_findings || [];
  let html = `
    <div class="meta-pills">
      <span class="pill">Пациентов в когорте: <strong>${fmtNum(data.cohort_patients_total)}</strong></span>
      <span class="pill">С завершённой врачебной ревизией (знаменатель): <strong>${fmtNum(data.reviewed_patients_count)}</strong></span>
      <span class="pill">Источник отрицаний: <code>${esc(data.absent_source || 'reviewed_finding')}</code></span>
    </div>
  `;
  const renderList = (arr, tone, title) => {
    if (!arr.length) return `<div class="sub-empty">${esc(title)}: нет данных.</div>`;
    let trs = '';
    arr.slice(0, 20).forEach((f) => {
      const pct = Number(f.frequency_pct || 0);
      const roles = f.by_role
        ? Object.entries(f.by_role).map(([k, v]) => `${esc(k)}: ${fmtNum(v)}`).join(', ')
        : '';
      trs += `
        <tr>
          <td><strong>${esc(f.label)}</strong> <code>${esc(f.concept_code)}</code>${roles ? `<div class="role-sub">${roles}</div>` : ''}</td>
          <td class="num">${fmtNum(f.patient_count)}</td>
          <td class="num">${pct.toFixed(1)}%</td>
          <td style="width:160px"><div class="single-bar"><span class="${tone}" style="width:${Math.min(100, pct)}%"></span></div></td>
        </tr>
      `;
    });
    return `
      <h4 class="sub-head">${esc(title)}</h4>
      <div class="table-scroll"><table class="data-table"><thead><tr><th>Признак HPO</th><th class="num">Пациентов</th><th class="num">Частота</th><th>Доля</th></tr></thead><tbody>${trs}</tbody></table></div>
    `;
  };
  html += renderList(present, 'bar-present', 'Подтверждённые признаки (Наличие / present)');
  html += renderList(absent, 'bar-absent', 'Исключённые врачом признаки (Отрицание / absent)');
  return html;
}

function renderSimilarView(data) {
  const results = Array.isArray(data.results) ? data.results : [];
  const qProf = data.query_profile || {};
  const slots = Array.isArray(qProf.slots) ? qProf.slots : [];
  const src = data.source_entity;
  const modeMap = {
    similarity: 'Похожие профили (Phenomizer, θ=0.75)',
    routing: 'Подбор исполнителя / врача (Маршрутизация, θ=1.0)',
    symmetric: 'Симметричная близость (1-в-1, θ=0.50)',
  };

  let headerPills = `<div class="meta-pills">
    <span class="pill pill-ok">Режим: <strong>${esc(modeMap[data.mode] || data.mode || 'similarity')}</strong></span>
    ${src && src.id != null ? `<span class="pill">Эталон: <strong>${esc(src.entity_name || ('#' + src.id))}</strong> (#${esc(src.id)})</span>` : ''}
    <span class="pill">Слотов запроса: <strong>${fmtNum(qProf.slots_count ?? slots.length)}</strong> · осей: <strong>${fmtNum(qProf.axes_count ?? 1)}</strong></span>
  </div>`;

  if (!results.length) {
    return headerPills + `<div class="empty-box">В выбранной витрине не найдено кандидатов выше порога min_score.</div>`;
  }

  const selIdx = Math.min(Math.max(0, selectedSimIndex), results.length - 1);
  let rowsHtml = '';
  results.forEach((item, idx) => {
    const ent = item.entity || {};
    const sim = item.similarity || {};
    const pct = Number(sim.score_pct ?? ((sim.score || 0) * 100));
    const exactCnt = (sim.exact_matches || []).length;
    const genCnt = (sim.generalized_matches || []).length;
    const matchedTot = Math.max(1, exactCnt + genCnt);
    const exactW = Math.min(100, pct * (exactCnt / matchedTot));
    const genW = Math.max(0, Math.min(100 - exactW, pct - exactW));
    const activeCls = idx === selIdx ? ' sim-row-active' : '';
    const title = ent.entity_name || `#${ent.id}`;
    rowsHtml += `
      <div class="sim-row${activeCls}" data-sim-idx="${idx}">
        <div class="sim-row-label" title="${esc(title)} (id=${esc(ent.id)})">
          <span class="sim-rank">${idx + 1}.</span>
          <span class="sim-name">${esc(title)}</span>
        </div>
        <div class="sim-bar-track" title="Точно: ${exactCnt} · Близко по дереву: ${genCnt}">
          <span class="sim-bar-exact" style="width:${exactW.toFixed(1)}%"></span>
          <span class="sim-bar-gen" style="width:${genW.toFixed(1)}%"></span>
        </div>
        <div class="sim-row-score">
          <strong>${pct.toFixed(1)}%</strong>
          <span class="sim-slots-sub">${fmtNum(sim.matched_slots || 0)}/${fmtNum(sim.total_slots || 0)}</span>
        </div>
      </div>
    `;
  });

  const inspected = results[selIdx] || {};
  const iEnt = inspected.entity || {};
  const iSim = inspected.similarity || {};
  const dirIcons = { broader: '↑ обобщ.', narrower: '↓ подтип', sideways: '↔ MICA' };

  const exactChips = (iSim.exact_matches || [])
    .map((m) => `<span class="sim-chip sim-chip-exact" title="${esc(m.path)} (IC=${esc(m.ic)})">✓ ${esc(m.name)}</span>`)
    .join('');
  const genChips = (iSim.generalized_matches || [])
    .map((gm) => {
      const d = dirIcons[gm.direction] || '≈';
      const mica = gm.mica_term && gm.direction === 'sideways' ? ` · MICA: ${gm.mica_term}` : '';
      return `<span class="sim-chip sim-chip-gen" title="${esc(gm.query_term)} → ${esc(gm.matched_term)}${esc(mica)} (${esc(gm.similarity)})">${esc(d)}: ${esc(gm.matched_term)} <em>(${Math.round(Number(gm.similarity || 0) * 100)}%)</em></span>`;
    })
    .join('');
  const missChips = (iSim.missing_terms || [])
    .map((mt) => `<span class="sim-chip sim-chip-miss">− ${esc(mt)}</span>`)
    .join('');
  const confChips = (iSim.xor_conflicts || [])
    .map((cf) => `<span class="sim-chip sim-chip-conf">⚠ ${esc(cf)}</span>`)
    .join('');

  return `
    ${headerPills}
    <div class="legend-bar">
      <span class="legend-item"><i style="background:#0f766e"></i>Точное совпадение узла</span>
      <span class="legend-item"><i style="background:#0284c7"></i>Обобщение / подтип / общий предок MICA (Lin-IC)</span>
      <span class="legend-item" style="margin-left:auto;color:var(--color-text-secondary,#64748b)">Кликните строку для расшифровки</span>
    </div>
    <div class="sim-list">${rowsHtml}</div>
    <div class="sim-detail-box">
      <div class="sim-detail-head">
        <strong>#${selIdx + 1} ${esc(iEnt.entity_name || ('#' + iEnt.id))}</strong>
        <span>Сходство: <strong>${Number(iSim.score_pct ?? 0).toFixed(1)}%</strong> · слотов: ${fmtNum(iSim.matched_slots || 0)}/${fmtNum(iSim.total_slots || 0)} · осей: ${fmtNum(iSim.covered_axes || 0)}/${fmtNum(iSim.total_axes || 0)}</span>
      </div>
      <div class="sim-chips">
        ${exactChips}${genChips}${missChips}${confChips}
      </div>
    </div>
  `;
}

function renderWorkspaceView(data) {
  const marts = data.datamarts || [];
  const axes = data.suggested_axes || [];
  const dmOpts = marts
    .map((m) => `<option value="${esc(m.slug)}" ${m.slug === data.selected_data_mart ? 'selected' : ''}>${esc(m.name)} (${esc(m.slug)})</option>`)
    .join('');
  const axisOpts = axes
    .map((a) => `<option value="${esc(a.path)}">${esc(a.name)} [${esc(a.path)}]</option>`)
    .join('');

  return `
    <div class="workspace-form">
      <div class="form-row">
        <label>Витрина данных
          <select id="ws-dm">${dmOpts}</select>
        </label>
        <label>Строки / серии (ось Y)
          <input id="ws-rows" list="ws-axes-list" placeholder="например orphan-diseases или stand-themes/kinship-role" value="${axes[0] ? esc(axes[0].path) : 'added-year'}"/>
        </label>
        <label>Столбцы (ось X, необяз.)
          <input id="ws-cols" list="ws-axes-list" placeholder="например added-year или added-month" value=""/>
        </label>
        <datalist id="ws-axes-list">${axisOpts}</datalist>
      </div>
      <div class="form-actions">
        <button type="button" id="ws-run-btn" class="btn-primary">Построить срез</button>
      </div>
    </div>
  `;
}

function toCsv(data) {
  const rows = data.rows || [];
  const cols = data.cols || [];
  const matrix = data.matrix || [];
  const rowTotals = data.row_totals || [];
  const escCsv = (s) => `"${String(s ?? '').replace(/"/g, '""')}"`;
  const lines = [];
  if (cols.length) {
    lines.push([escCsv((data.rows_axis && data.rows_axis.name) || 'Row'), ...cols.map((c) => escCsv(c.name)), '"Distinct_Total"'].join(','));
    rows.forEach((r, i) => {
      lines.push([escCsv(r.name), ...(matrix[i] || []).map((v) => Number(v || 0)), Number(rowTotals[i] || 0)].join(','));
    });
  } else {
    lines.push(['"Bucket"', '"Path"', '"Count"'].join(','));
    rows.forEach((r, i) => {
      lines.push([escCsv(r.name), escCsv(r.path), Number(rowTotals[i] || 0)].join(','));
    });
  }
  return lines.join('\n');
}

function downloadBlob(content, filename, mime) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function render(data) {
  currentData = data;
  const root = document.getElementById('app');
  if (!root) return;
  if (!data) {
    root.innerHTML = `<div class="card"><div class="empty-box">Ожидание данных среза EDW…</div></div>`;
    return;
  }
  if (data.truncated) {
    root.innerHTML = `<div class="card"><div class="empty-box">${esc(data.message)}</div></div>`;
    return;
  }

  const kind = data.view_kind || 'pivot';
  if (activeMode === 'auto') {
    activeMode = pickDefaultMode(data);
  }

  const showChartSwitcher = kind === 'pivot' || kind === 'timeline';
  const hasCols = Array.isArray(data.cols) && data.cols.length > 0;
  const canUpdateCtx = Boolean(hostCaps && hostCaps.updateModelContext);

  let modeButtons = '';
  if (showChartSwitcher) {
    const modes = [
      ['bar', 'Столбцы'],
      ...(hasCols ? [['line', 'Линии'], ['stacked', 'Стек'], ['heatmap', 'Heatmap']] : []),
      ['table', 'Таблица'],
    ];
    modeButtons = `<div class="btn-group">${modes
      .map(([m, lbl]) => `<button type="button" data-mode="${m}" class="btn-tab ${activeMode === m ? 'active' : ''}">${lbl}</button>`)
      .join('')}</div>`;
  }

  let bodyHtml = '';
  if (kind === 'workspace') {
    bodyHtml = renderWorkspaceView(data);
  } else if (kind === 'profile') {
    bodyHtml = renderProfileView(data);
  } else if (kind === 'similar') {
    bodyHtml = renderSimilarView(data);
  } else {
    if (activeMode === 'table') bodyHtml = renderTable(data);
    else if (activeMode === 'heatmap') bodyHtml = renderHeatmap(data);
    else bodyHtml = renderLineOrBarSvg(data, activeMode);
  }

  const extraMeta = [];
  if (data.bucket_semantics) {
    extraMeta.push(
      data.bucket_semantics === 'exclusive'
        ? '<span class="pill pill-ok">Корзины взаимоисключающие (XOR)</span>'
        : '<span class="pill pill-warn">Корзины пересекающиеся (OR: объект может входить в несколько групп)</span>'
    );
  }
  if (data.status_breakdown_totals) {
    const sb = data.status_breakdown_totals;
    extraMeta.push(
      `<span class="pill">Статусы диагнозов: подтв. <strong>${fmtNum(sb.confirmed || 0)}</strong> · предпол. <strong>${fmtNum(sb.suspected || 0)}</strong> · неуточн. <strong>${fmtNum(sb.unknown || 0)}</strong></span>`
    );
  }
  if (data.unassigned_count && data.unassigned_count.rows != null) {
    extraMeta.push(`<span class="pill">Без тега строки: <strong>${fmtNum(data.unassigned_count.rows)}</strong></span>`);
  }

  root.innerHTML = `
    <div class="card">
      <div class="card-header">
        <div>
          <h3 class="card-title">${esc(data.title || 'Аналитический срез EDW')}</h3>
          ${data.subtitle ? `<div class="card-subtitle">${esc(data.subtitle)}</div>` : ''}
        </div>
        <div class="header-controls">
          ${modeButtons}
          ${showChartSwitcher ? `<button type="button" id="btn-csv" class="btn-ghost" title="Скачать CSV">CSV</button>` : ''}
          ${showChartSwitcher && activeMode !== 'table' && activeMode !== 'heatmap' ? `<button type="button" id="btn-svg" class="btn-ghost" title="Скачать SVG">SVG</button>` : ''}
          ${canUpdateCtx && kind !== 'workspace' ? `<button type="button" id="btn-ctx" class="btn-ghost" title="Прикрепить срез к следующему сообщению">+ В контекст</button>` : ''}
        </div>
      </div>
      ${extraMeta.length ? `<div class="meta-pills">${extraMeta.join('')}</div>` : ''}
      <div class="card-body">${bodyHtml}</div>
      ${renderTelemetryBar(data.telemetry)}
    </div>
  `;

  root.querySelectorAll('[data-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      activeMode = btn.getAttribute('data-mode') || 'bar';
      render(currentData);
    });
  });

  root.querySelectorAll('[data-sim-idx]').forEach((rowEl) => {
    rowEl.addEventListener('click', () => {
      selectedSimIndex = Number(rowEl.getAttribute('data-sim-idx') || 0);
      render(currentData);
    });
  });

  const csvBtn = document.getElementById('btn-csv');
  if (csvBtn) {
    csvBtn.addEventListener('click', () => {
      downloadBlob(toCsv(currentData), 'edw_slice.csv', 'text/csv;charset=utf-8');
    });
  }

  const svgBtn = document.getElementById('btn-svg');
  if (svgBtn) {
    svgBtn.addEventListener('click', () => {
      const svgEl = root.querySelector('svg.chart-svg');
      if (svgEl) {
        downloadBlob(svgEl.outerHTML, 'edw_chart.svg', 'image/svg+xml;charset=utf-8');
      }
    });
  }

  const ctxBtn = document.getElementById('btn-ctx');
  if (ctxBtn) {
    ctxBtn.addEventListener('click', async () => {
      const label = currentData.title || 'Срез EDW';
      const summary = JSON.stringify(
        {
          title: currentData.title,
          data_mart: currentData.data_mart,
          bucket_semantics: currentData.bucket_semantics,
          total_distinct_entities: currentData.total_distinct_entities,
          rows: (currentData.rows || []).slice(0, 15),
          cols: (currentData.cols || []).slice(0, 15),
          row_totals: (currentData.row_totals || []).slice(0, 15),
        },
        null,
        2
      );
      try {
        await app.updateModelContext({
          content: [
            {
              type: 'text',
              text: `Выбранный аналитический срез EDW:\n${summary}`,
              _meta: { 'com.google.antigravity/ui': { label } },
            },
          ],
        });
        ctxBtn.textContent = '✓ Прикреплено';
      } catch (_err) {
        ctxBtn.textContent = 'Ошибка';
      }
    });
  }

  const wsRunBtn = document.getElementById('ws-run-btn');
  if (wsRunBtn) {
    wsRunBtn.addEventListener('click', async () => {
      const dm = document.getElementById('ws-dm')?.value || '';
      const r = document.getElementById('ws-rows')?.value.trim() || '';
      const c = document.getElementById('ws-cols')?.value.trim() || '';
      if (!r) return;
      wsRunBtn.disabled = true;
      wsRunBtn.textContent = 'Построение…';
      try {
        const res = await app.callServerTool({
          name: 'edw_pivot',
          arguments: {
            data_mart: dm || undefined,
            rows: r,
            cols: c || undefined,
          },
        });
        activeMode = 'auto';
        if (res && res.structuredContent) {
          render(res.structuredContent);
        }
      } catch (err) {
        wsRunBtn.disabled = false;
        wsRunBtn.textContent = `Ошибка: ${err?.message || err}`;
      }
    });
  }
}

app.ontoolinput = ({ arguments: args }) => {
  activeMode = 'auto';
  selectedSimIndex = 0;
  renderLoading(args);
};

app.ontoolresult = (result) => {
  activeMode = 'auto';
  selectedSimIndex = 0;
  render((result && result.structuredContent) || null);
};

app.onhostcontextchanged = (ctx) => {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

(async () => {
  try {
    await app.connect();
    hostCaps = app.getHostCapabilities() || {};
    const ctx = app.getHostContext();
    if (ctx?.theme) applyDocumentTheme(ctx.theme);
    if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
    if (currentData) render(currentData);
  } catch (_err) {
    // Standalone preview fallback
  }
})();
