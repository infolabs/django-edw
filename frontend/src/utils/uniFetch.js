export default function uniFetch(input, init) {
  const fetchFn = typeof globalThis !== 'undefined' && globalThis.fetch
    ? globalThis.fetch
    : fetch;
  return fetchFn.call(globalThis, input, init);
}
