function matches(el, selector) {
  if (!el || el.nodeType !== 1)
    return false;
  const fn = el.matches || el.webkitMatchesSelector || el.mozMatchesSelector || el.msMatchesSelector;
  return fn ? fn.call(el, selector) : false;
}

export function closest(el, selector) {
  if (!el || !selector)
    return null;
  if (typeof el.closest === 'function')
    return el.closest(selector);
  let cur = el;
  while (cur) {
    if (matches(cur, selector))
      return cur;
    cur = cur.parentElement;
  }
  return null;
}

export function parentsUntil(el, selector, filter) {
  const result = [];
  if (!el)
    return result;

  let cur = el.parentElement;
  while (cur && (!selector || !matches(cur, selector))) {
    if (!filter || matches(cur, filter))
      result.push(cur);
    cur = cur.parentElement;
  }
  return result;
}
