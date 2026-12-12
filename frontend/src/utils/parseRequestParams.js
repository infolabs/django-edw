function parseIntList(param, name) {
  const ret = [];
  const raw = param.slice(name.length + 1);
  if (!raw)
    return ret;
  for (const value of raw.split(',')) {
    const trimmed = value.trim();
    if (!trimmed)
      continue;
    const num = parseInt(trimmed, 10);
    if (!Number.isNaN(num))
      ret.push(num);
  }
  return ret;
}

export default function parseRequestParams(request_params = []) {
  let term_ids = [],
    subj_ids = [],
    limit = -1,
    options_arr = [];

  if (!Array.isArray(request_params))
    return {term_ids, subj_ids, limit, options_arr};

  for (const param of request_params) {
    if (typeof param !== 'string')
      continue;
    if (param.startsWith('terms=')) {
      term_ids = parseIntList(param, 'terms');
    } else if (param.startsWith('subj=')) {
      subj_ids = parseIntList(param, 'subj');
    } else if (param.startsWith('limit=')) {
      const parsedLimit = parseIntList(param, 'limit');
      limit = parsedLimit.length ? parsedLimit[0] : -1;
    } else {
      options_arr.push(param.replace(/[\[\]]/g, ''));
    }
  }
  return {term_ids, subj_ids, limit, options_arr};
}
