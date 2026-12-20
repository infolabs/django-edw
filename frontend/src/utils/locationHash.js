const DM_PREFIX = '~dm';
const TERMS_PREFIX = 't=';
const OFFSET_PREFIX = 'o=';
const ALIKE_PREFIX = 'a=';
const SIMILAR_PREFIX = 's=';
const DATE_FROM_PREFIX = 'f=';
const DATE_TO_PREFIX = 'u=';

// Supports negative term IDs (boolean NOT operator, e.g. t=51,-221) without catastrophic backtracking.
const TERMS_REGEX_POSTFIX = TERMS_PREFIX + '(-?[0-9]+(?:,-?[0-9]+)*)?';
const OFFSET_REGEX_POSTFIX = OFFSET_PREFIX + '([0-9]+)';
const ALIKE_REGEX_POSTFIX = ALIKE_PREFIX + '([0-9]+)';
const SIMILAR_REGEX_POSTFIX = SIMILAR_PREFIX + '([0-9]+)';
const DATE_FROM_REGEX_POSTFIX = DATE_FROM_PREFIX + '([0-9]{4}-[0-9]{2}-[0-9]{2})';
const DATE_TO_REGEX_POSTFIX = DATE_TO_PREFIX + '([0-9]{4}-[0-9]{2}-[0-9]{2})';


function replaceHash(newhash, stripQueryDateParams = false) {
  if (typeof window === 'undefined' || !window.history || !window.history.replaceState)
    return;
  const loc = window.location || {};
  let search = loc.search || '';
  let searchMutated = false;
  if (stripQueryDateParams && search && typeof URLSearchParams === 'function') {
    const params = new URLSearchParams(search);
    for (const k of ['date_from', 'date_to', 'year']) {
      if (params.has(k)) {
        params.delete(k);
        searchMutated = true;
      }
    }
    if (searchMutated) {
      const nextQs = params.toString();
      search = nextQs ? `?${nextQs}` : '';
    }
  }
  let normalized = `${newhash || ''}`;
  if (normalized.length && normalized.charAt(0) !== '#')
    normalized = `#${normalized}`;
  if (!normalized.length || normalized === '#') {
    normalized = `${loc.pathname || '/'}${search}`;
  } else if (searchMutated) {
    normalized = `${loc.pathname || '/'}${search}${normalized}`;
  }
  window.history.replaceState(undefined, undefined, normalized);
}


function setHash(hash, head, postfix, data) {
  const cleaned = (hash || '').replace(new RegExp(head + postfix, 'g'), '');
  if (data === null || data === undefined || data === '')
    return cleaned;
  return cleaned + head + data;
}


export function setOffset(dataMartId, offset) {
  const currentHash = (typeof window !== 'undefined' && window.location && window.location.hash) || '';
  const hashHead = `${DM_PREFIX}${dataMartId}`;
  const nextHash = setHash(currentHash, hashHead, OFFSET_REGEX_POSTFIX, OFFSET_PREFIX + (offset || 0));
  replaceHash(nextHash);
}


export function setDatamartHash(dataMartId, terms_ids = [], offset = 0) {
  let hash = (typeof window !== 'undefined' && window.location && window.location.hash) || '';
  const hashHead = `${DM_PREFIX}${dataMartId}`;
  const serializedTerms = Array.isArray(terms_ids) && terms_ids.length
    ? TERMS_PREFIX + terms_ids.join(',')
    : '';
  hash = setHash(hash, hashHead, TERMS_REGEX_POSTFIX, serializedTerms);
  hash = setHash(hash, hashHead, OFFSET_REGEX_POSTFIX, OFFSET_PREFIX + (offset || 0));
  replaceHash(hash);
}


export function setAlike(dataMartId, alikeId) {
  let hash = (typeof window !== 'undefined' && window.location && window.location.hash) || '';
  const hashHead = `${DM_PREFIX}${dataMartId}`;
  hash = setHash(
    hash,
    hashHead,
    ALIKE_REGEX_POSTFIX,
    alikeId ? `${ALIKE_PREFIX}${alikeId}` : ''
  );
  replaceHash(hash);
}


export function setSimilar(dataMartId, similarId) {
  let hash = (typeof window !== 'undefined' && window.location && window.location.hash) || '';
  const hashHead = `${DM_PREFIX}${dataMartId}`;
  hash = setHash(
    hash,
    hashHead,
    SIMILAR_REGEX_POSTFIX,
    similarId ? `${SIMILAR_PREFIX}${similarId}` : ''
  );
  replaceHash(hash);
}


export function setDateRangeHash(dataMartId, dateFrom = '', dateTo = '', offset = 0) {
  let hash = (typeof window !== 'undefined' && window.location && window.location.hash) || '';
  const hashHead = `${DM_PREFIX}${dataMartId}`;
  const cleanFrom = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(dateFrom || '') ? `${DATE_FROM_PREFIX}${dateFrom}` : '';
  const cleanTo = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(dateTo || '') ? `${DATE_TO_PREFIX}${dateTo}` : '';
  hash = setHash(hash, hashHead, DATE_FROM_REGEX_POSTFIX, cleanFrom);
  hash = setHash(hash, hashHead, DATE_TO_REGEX_POSTFIX, cleanTo);
  hash = setHash(hash, hashHead, OFFSET_REGEX_POSTFIX, OFFSET_PREFIX + (offset || 0));
  replaceHash(hash, true);
}


export function getQueryDateRange(rawSearch) {
  const search = typeof rawSearch === 'string'
    ? rawSearch
    : ((typeof window !== 'undefined' && window.location && window.location.search) || '');
  if (!search || typeof URLSearchParams !== 'function')
    return { date_from: '', date_to: '' };
  const params = new URLSearchParams(search);
  const rawFrom = (params.get('date_from') || '').trim();
  const rawTo = (params.get('date_to') || '').trim();
  const isoRe = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/;
  let date_from = isoRe.test(rawFrom) ? rawFrom : '';
  let date_to = isoRe.test(rawTo) ? rawTo : '';
  if (!date_from && !date_to) {
    const rawYear = (params.get('year') || '').trim();
    if (/^[0-9]{4}$/.test(rawYear)) {
      const yr = parseInt(rawYear, 10);
      if (yr >= 1900 && yr <= 2100) {
        date_from = `${rawYear}-01-01`;
        date_to = `${rawYear}-12-31`;
      }
    }
  }
  if (date_from && date_to && date_from > date_to) {
    const tmp = date_from;
    date_from = date_to;
    date_to = tmp;
  }
  return { date_from, date_to };
}


export function resolveInitialDateRange(dataMartId, rawSearch) {
  const hashData = getDatamartsData()[dataMartId];
  if (hashData && (hashData.date_from || hashData.date_to)) {
    return {
      date_from: hashData.date_from || '',
      date_to: hashData.date_to || '',
    };
  }
  return getQueryDateRange(rawSearch);
}


function setData(dataMarts, postfix, key, func) {
  const rawHash = (typeof window !== 'undefined' && window.location && window.location.hash) || '';
  if (!rawHash)
    return;
  const regex = new RegExp(DM_PREFIX + '([a-zA-Z0-9_-]+)' + postfix, 'g');
  let matches;
  while ((matches = regex.exec(rawHash)) !== null) {
    const value = func(matches);
    if (value === undefined)
      continue;
    const mart = dataMarts[matches[1]] || {};
    mart[key] = value;
    dataMarts[matches[1]] = mart;
  }
}


export function getDatamartsData() {
  const dataMarts = {};
  setData(dataMarts, ALIKE_REGEX_POSTFIX, 'alike', (m) => parseInt(m[2], 10));
  setData(dataMarts, SIMILAR_REGEX_POSTFIX, 'similar_to', (m) => parseInt(m[2], 10));
  setData(dataMarts, OFFSET_REGEX_POSTFIX, 'offset', (m) => parseInt(m[2], 10));
  setData(dataMarts, DATE_FROM_REGEX_POSTFIX, 'date_from', (m) => m[2] || undefined);
  setData(dataMarts, DATE_TO_REGEX_POSTFIX, 'date_to', (m) => m[2] || undefined);
  setData(dataMarts, TERMS_REGEX_POSTFIX, 'terms', (m) => {
    if (!m[2])
      return [];
    return m[2]
      .split(',')
      .map((x) => parseInt(x, 10))
      .filter((n) => !Number.isNaN(n));
  });

  return dataMarts;
}
