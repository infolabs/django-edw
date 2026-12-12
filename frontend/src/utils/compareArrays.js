function compareValues(x, y) {
  if (typeof x === 'number' && typeof y === 'number')
    return x - y;
  const sx = String(x);
  const sy = String(y);
  return sx < sy ? -1 : (sx > sy ? 1 : 0);
}

export default function compareArrays(a = [], b = []) {
  if (a === b)
    return true;

  if (!Array.isArray(a) || !Array.isArray(b))
    return false;

  if (a.length !== b.length)
    return false;

  const sortedA = a.slice().sort(compareValues);
  const sortedB = b.slice().sort(compareValues);

  for (let i = 0; i < sortedA.length; i++) {
    if (sortedA[i] !== sortedB[i])
      return false;
  }
  return true;
}
