function normalizeMetaToken(raw) {
  return String(raw || '').trim().toLowerCase();
}

export function formatPubDate(extra) {
  if (!extra || typeof extra !== 'object')
    return '';
  if (extra.published_date_display)
    return String(extra.published_date_display).trim();
  if (!extra.published_at)
    return '';
  try {
    const dt = new Date(extra.published_at);
    if (Number.isNaN(dt.getTime()))
      return '';
    return dt.toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' }).replace(/\s*г\.$/, '');
  } catch (_e) {
    return '';
  }
}

export function isEmotionalOrInternalMark(mark) {
  if (!mark)
    return false;
  const path = String(mark.path || '');
  if (path.indexOf('emocionalnaya-okraska') === 0 || path.indexOf('gradient/') === 0)
    return true;
  const vcls = Array.isArray(mark.view_class) ? mark.view_class : [];
  for (let i = 0; i < vcls.length; i++) {
    const token = String(vcls[i] || '');
    if (token === 'emotion-default' || token.indexOf('emotion-') === 0)
      return true;
  }
  return false;
}

export function isVisibleRibbonMark(mark) {
  if (!mark || !Array.isArray(mark.values) || !mark.values.length)
    return false;
  if (isEmotionalOrInternalMark(mark))
    return false;
  const vcls = Array.isArray(mark.view_class) ? mark.view_class : [];
  return vcls.indexOf('hidden') === -1 && vcls.indexOf('hide-in-ribbon') === -1;
}

export function getVisibleRibbonMarks(marks = []) {
  if (!Array.isArray(marks) || !marks.length)
    return [];
  return marks.filter(isVisibleRibbonMark);
}

export function extractPubRubrics(data, marks = []) {
  const isPerson = Boolean(data && data.entity_model === 'person');
  if (isPerson || !data || !data.extra || !Array.isArray(data.extra.rubrics)) {
    return { allRubrics: [], primaryRubrics: [] };
  }

  const excluded = new Set();
  if (Array.isArray(marks)) {
    for (let i = 0; i < marks.length; i++) {
      const mk = marks[i];
      if (!mk || !Array.isArray(mk.values))
        continue;
      const vcls = Array.isArray(mk.view_class) ? mk.view_class : [];
      const shouldExcludeFromRubrics = (
        isVisibleRibbonMark(mk) ||
        isEmotionalOrInternalMark(mk) ||
        vcls.indexOf('hidden') !== -1 ||
        vcls.indexOf('hide-in-tags') !== -1
      );
      if (shouldExcludeFromRubrics) {
        mk.values.forEach((v) => {
          const norm = normalizeMetaToken(v);
          if (norm)
            excluded.add(norm);
        });
      }
    }
  }

  const allRubrics = [];
  const seen = new Set();
  for (let i = 0; i < data.extra.rubrics.length; i++) {
    const label = String(data.extra.rubrics[i] || '').trim();
    if (!label)
      continue;
    const norm = normalizeMetaToken(label);
    if (excluded.has(norm) || seen.has(norm))
      continue;
    seen.add(norm);
    allRubrics.push(label);
  }

  return {
    allRubrics,
    primaryRubrics: allRubrics.slice(0, 1),
  };
}

export function filterVisibleCharacteristics(data, characteristics = [], marks = [], mode = 'list') {
  if (!Array.isArray(characteristics) || !characteristics.length)
    return [];

  const isPerson = Boolean(data && data.entity_model === 'person');
  const visibleRibbons = !isPerson ? getVisibleRibbonMarks(marks) : [];
  const { primaryRubrics } = !isPerson ? extractPubRubrics(data, marks) : { primaryRubrics: [] };

  const shownTokens = new Set();
  if (mode === 'list' && !isPerson) {
    visibleRibbons.forEach((mk) => {
      (mk.values || []).forEach((v) => {
        const norm = normalizeMetaToken(v);
        if (norm)
          shownTokens.add(norm);
      });
    });
    primaryRubrics.forEach((r) => {
      const norm = normalizeMetaToken(r);
      if (norm)
        shownTokens.add(norm);
    });
    if (Array.isArray(marks)) {
      marks.forEach((mk) => {
        if (isEmotionalOrInternalMark(mk) && Array.isArray(mk.values)) {
          mk.values.forEach((v) => {
            const norm = normalizeMetaToken(v);
            if (norm)
              shownTokens.add(norm);
          });
        }
      });
    }
  }

  const result = [];
  for (let i = 0; i < characteristics.length; i++) {
    const ch = characteristics[i];
    if (!ch || !Array.isArray(ch.values) || !ch.values.length)
      continue;
    const path = String(ch.path || '');
    if (path === 'entity/publication_wrapper/redirect-url')
      continue;
    const vcls = Array.isArray(ch.view_class) ? ch.view_class : [];
    if (vcls.indexOf('hidden') !== -1 || vcls.indexOf('hide-in-characteristics') !== -1)
      continue;
    if (mode === 'balloon' && vcls.indexOf('hide-in-baloon') !== -1)
      continue;
    if (
      mode === 'list' && (
        vcls.indexOf('hide-in-attrs') !== -1 ||
        vcls.indexOf('hide-in-ribbon') !== -1 ||
        vcls.indexOf('hide-in-baloon') !== -1
      )
    ) {
      continue;
    }

    if (mode === 'list' && !isPerson) {
      if ((visibleRibbons.length > 0 || primaryRubrics.length > 0) && path.indexOf('publication-genre') === 0)
        continue;
      if (primaryRubrics.length > 0 && path.indexOf('publication-subject') === 0)
        continue;

      const filteredValues = ch.values.filter((v) => {
        const norm = normalizeMetaToken(v);
        return Boolean(norm) && !shownTokens.has(norm);
      });
      if (!filteredValues.length)
        continue;
      result.push(filteredValues.length === ch.values.length ? ch : { ...ch, values: filteredValues });
    } else {
      result.push(ch);
    }
  }

  return result;
}

export function filterNonDuplicateListTags(data, marks = []) {
  if (!Array.isArray(marks) || !marks.length)
    return [];
  const { primaryRubrics } = extractPubRubrics(data, marks);
  const shown = new Set(primaryRubrics.map(normalizeMetaToken).filter(Boolean));

  return marks.filter((child) => {
    if (!child || !Array.isArray(child.values) || !child.values.length)
      return false;
    if (isVisibleRibbonMark(child) || isEmotionalOrInternalMark(child))
      return false;
    const path = String(child.path || '');
    if (path.indexOf('entity/') === 0)
      return false;
    const classes = Array.isArray(child.view_class) ? child.view_class : [];
    if (classes.includes('hidden') || classes.includes('hide-in-tags'))
      return false;
    return child.values.some((v) => {
      const norm = normalizeMetaToken(v);
      return Boolean(norm) && !shown.has(norm);
    });
  });
}
