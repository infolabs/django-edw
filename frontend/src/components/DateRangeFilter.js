import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import tr from '../utils/i18n';


const SLIDER_STEPS = 1000;
const LOG_SCALE_DAYS = 7;
const DAY_MS = 86400000;
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;


export function formatRuDate(iso) {
  if (!ISO_DATE_RE.test(iso || ''))
    return iso || '';
  return `${iso.slice(8, 10)}.${iso.slice(5, 7)}.${iso.slice(0, 4)}`;
}


const DateRangeFilter = React.memo(function DateRangeFilter({
  dateBounds,
  dateFrom = '',
  dateTo = '',
  onChange,
}) {
  const todayStr = useMemo(() => new Date().toISOString().slice(0, 10), []);
  const boundsMinIso = ISO_DATE_RE.test(dateBounds && dateBounds.min) ? dateBounds.min : '2017-01-01';
  const rawMax = ISO_DATE_RE.test(dateBounds && dateBounds.max) ? dateBounds.max : todayStr;
  const boundsMaxIso = rawMax >= boundsMinIso ? rawMax : todayStr;

  const boundsMinDays = Math.floor(Date.parse(`${boundsMinIso}T00:00:00Z`) / DAY_MS);
  const boundsMaxDays = Math.max(boundsMinDays, Math.floor(Date.parse(`${boundsMaxIso}T00:00:00Z`) / DAY_MS));
  const totalRangeDays = Math.max(1, boundsMaxDays - boundsMinDays);
  const sliderLogDenom = Math.log1p(totalRangeDays / LOG_SCALE_DAYS);

  const isoToOffset = useCallback((isoStr, fallbackOffset) => {
    if (!ISO_DATE_RE.test(isoStr || ''))
      return fallbackOffset;
    const d = Math.floor(Date.parse(`${isoStr}T00:00:00Z`) / DAY_MS);
    return Math.max(0, Math.min(totalRangeDays, d - boundsMinDays));
  }, [boundsMinDays, totalRangeDays]);

  const offsetToIso = useCallback((offset) => {
    const clamped = Math.max(0, Math.min(totalRangeDays, Math.round(offset)));
    return new Date((boundsMinDays + clamped) * DAY_MS).toISOString().slice(0, 10);
  }, [boundsMinDays, totalRangeDays]);

  const offsetToSliderPos = useCallback((offset) => {
    if (totalRangeDays <= 0 || sliderLogDenom <= 0)
      return SLIDER_STEPS;
    const clamped = Math.max(0, Math.min(totalRangeDays, offset));
    const ageDays = totalRangeDays - clamped;
    const frac = 1 - Math.log1p(ageDays / LOG_SCALE_DAYS) / sliderLogDenom;
    return Math.max(0, Math.min(SLIDER_STEPS, Math.round(frac * SLIDER_STEPS)));
  }, [sliderLogDenom, totalRangeDays]);

  const sliderPosToOffset = useCallback((pos) => {
    if (totalRangeDays <= 0 || sliderLogDenom <= 0)
      return 0;
    const clampedPos = Math.max(0, Math.min(SLIDER_STEPS, Number(pos) || 0));
    if (clampedPos <= 0)
      return 0;
    if (clampedPos >= SLIDER_STEPS)
      return totalRangeDays;
    const u = 1 - clampedPos / SLIDER_STEPS;
    const ageDays = LOG_SCALE_DAYS * Math.expm1(u * sliderLogDenom);
    return Math.max(0, Math.min(totalRangeDays, Math.round(totalRangeDays - ageDays)));
  }, [sliderLogDenom, totalRangeDays]);

  const [draftRange, setDraftRange] = useState({ dateFrom, dateTo });
  const dragActiveRef = useRef(false);
  const debounceTimerRef = useRef(null);

  useEffect(() => {
    if (!dragActiveRef.current) {
      setDraftRange({ dateFrom: dateFrom || '', dateTo: dateTo || '' });
    }
  }, [dateFrom, dateTo]);

  useEffect(() => () => {
    if (debounceTimerRef.current)
      clearTimeout(debounceTimerRef.current);
  }, []);

  const effFrom = draftRange.dateFrom;
  const effTo = draftRange.dateTo;

  const minOff = effFrom ? isoToOffset(effFrom, 0) : 0;
  const maxOff = effTo ? isoToOffset(effTo, totalRangeDays) : totalRangeDays;
  const loOff = Math.min(minOff, maxOff);
  const hiOff = Math.max(minOff, maxOff);
  const posLo = offsetToSliderPos(loOff);
  const posHi = offsetToSliderPos(hiOff);

  const fMin = posLo / SLIDER_STEPS;
  const fMax = posHi / SLIDER_STEPS;
  const leftShift = (7 * (1 - 2 * fMin)).toFixed(2);
  const rightShift = (7 * (2 * fMax - 1)).toFixed(2);

  const scaleTicks = useMemo(() => {
    const startLbl = (boundsMinIso.slice(0, 4) === boundsMaxIso.slice(0, 4) && totalRangeDays < 320)
      ? `${boundsMinIso.slice(8, 10)}.${boundsMinIso.slice(5, 7)}`
      : boundsMinIso.slice(0, 4);
    const endLbl = boundsMaxIso >= todayStr
      ? tr('today')
      : ((boundsMinIso.slice(0, 4) === boundsMaxIso.slice(0, 4) && totalRangeDays < 320)
          ? `${boundsMaxIso.slice(8, 10)}.${boundsMaxIso.slice(5, 7)}`
          : boundsMaxIso.slice(0, 4));

    const candidates = [
      { days: 3650, label: tr('10 y.') },
      { days: 1825, label: tr('5 y.') },
      { days: 1095, label: tr('3 y.') },
      { days: 365, label: tr('1 y.') },
      { days: 90, label: tr('3 mo.') },
      { days: 30, label: tr('30 d.') },
      { days: 7, label: tr('7 d.') },
    ];
    const interior = [];
    let lastPct = 0;
    for (const cand of candidates) {
      if (cand.days <= 0 || cand.days >= totalRangeDays)
        continue;
      const pos = offsetToSliderPos(totalRangeDays - cand.days);
      const frac = pos / SLIDER_STEPS;
      const pct = frac * 100;
      if (pct < 16.5 || pct > 81.5)
        continue;
      if (pct - lastPct < 16.5)
        continue;
      const pxShift = (7 * (1 - 2 * frac)).toFixed(2);
      interior.push({
        key: cand.days,
        label: cand.label,
        left: `calc(${pct.toFixed(2)}% + ${pxShift}px)`,
      });
      lastPct = pct;
    }
    return { startLbl, endLbl, interior };
  }, [boundsMaxIso, boundsMinIso, offsetToSliderPos, todayStr, totalRangeDays]);

  const scheduleCommit = useCallback((nextFrom, nextTo) => {
    if (debounceTimerRef.current)
      clearTimeout(debounceTimerRef.current);
    debounceTimerRef.current = setTimeout(() => {
      debounceTimerRef.current = null;
      dragActiveRef.current = false;
      onChange(nextFrom, nextTo);
    }, 180);
  }, [onChange]);

  const commitImmediate = useCallback((nextFrom, nextTo) => {
    if (debounceTimerRef.current) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    dragActiveRef.current = false;
    setDraftRange({ dateFrom: nextFrom, dateTo: nextTo });
    onChange(nextFrom, nextTo);
  }, [onChange]);

  const handleSliderMin = useCallback((e) => {
    const parsed = parseInt(e.target.value, 10);
    const vMin = Number.isFinite(parsed) ? Math.max(0, Math.min(SLIDER_STEPS, parsed)) : 0;
    const vMax = Math.max(vMin, posHi);
    const offMin = sliderPosToOffset(vMin);
    const offMax = sliderPosToOffset(vMax);
    const isFull = offMin <= 0 && offMax >= totalRangeDays;
    const nextFrom = isFull ? '' : offsetToIso(offMin);
    const nextTo = isFull ? '' : offsetToIso(offMax);
    dragActiveRef.current = true;
    setDraftRange({ dateFrom: nextFrom, dateTo: nextTo });
    scheduleCommit(nextFrom, nextTo);
  }, [offsetToIso, posHi, scheduleCommit, sliderPosToOffset, totalRangeDays]);

  const handleSliderMax = useCallback((e) => {
    const parsed = parseInt(e.target.value, 10);
    const vMax = Number.isFinite(parsed) ? Math.max(0, Math.min(SLIDER_STEPS, parsed)) : SLIDER_STEPS;
    const vMin = Math.min(posLo, vMax);
    const offMin = sliderPosToOffset(vMin);
    const offMax = sliderPosToOffset(vMax);
    const isFull = offMin <= 0 && offMax >= totalRangeDays;
    const nextFrom = isFull ? '' : offsetToIso(offMin);
    const nextTo = isFull ? '' : offsetToIso(offMax);
    dragActiveRef.current = true;
    setDraftRange({ dateFrom: nextFrom, dateTo: nextTo });
    scheduleCommit(nextFrom, nextTo);
  }, [offsetToIso, posLo, scheduleCommit, sliderPosToOffset, totalRangeDays]);

  const handleFromInput = useCallback((e) => {
    const nextFrom = e.target.value || '';
    let nextTo = effTo;
    if (nextFrom && nextTo && nextFrom > nextTo)
      nextTo = nextFrom;
    commitImmediate(nextFrom, nextTo);
  }, [commitImmediate, effTo]);

  const handleToInput = useCallback((e) => {
    const nextTo = e.target.value || '';
    let nextFrom = effFrom;
    if (nextFrom && nextTo && nextTo < nextFrom)
      nextFrom = nextTo;
    commitImmediate(nextFrom, nextTo);
  }, [commitImmediate, effFrom]);

  const refEnd = boundsMaxIso < todayStr ? boundsMaxIso : todayStr;
  const computeDaysBackStart = useCallback((daysBack) => {
    const raw = new Date(Date.parse(`${refEnd}T00:00:00Z`) - (daysBack - 1) * DAY_MS).toISOString().slice(0, 10);
    return raw < boundsMinIso ? boundsMinIso : raw;
  }, [boundsMinIso, refEnd]);

  const presets = useMemo(() => {
    const start7 = computeDaysBackStart(7);
    const start30 = computeDaysBackStart(30);
    const startYear = computeDaysBackStart(365);
    return [
      {
        key: '7',
        label: tr('7 d.'),
        active: Boolean(effFrom && effFrom === start7 && effTo === refEnd),
        apply: () => commitImmediate(start7, refEnd),
      },
      {
        key: '30',
        label: tr('30 d.'),
        active: Boolean(effFrom && effFrom === start30 && effTo === refEnd),
        apply: () => commitImmediate(start30, refEnd),
      },
      {
        key: 'year',
        label: tr('Year'),
        active: Boolean(effFrom && effFrom === startYear && effTo === refEnd),
        apply: () => commitImmediate(startYear, refEnd),
      },
      {
        key: 'all',
        label: tr('All'),
        active: !effFrom && !effTo,
        apply: () => commitImmediate('', ''),
      },
    ];
  }, [commitImmediate, computeDaysBackStart, effFrom, effTo, refEnd]);

  const titleLabel = (dateBounds && dateBounds.label) ? dateBounds.label : tr('Period');
  const hasSelection = Boolean(effFrom || effTo);

  return (
    <div className="dm-date-filter">
      <div className="dm-date-head">
        <span className="dm-date-title">{titleLabel}</span>
        {hasSelection && (
          <button
            type="button"
            className="dm-date-reset"
            onClick={() => commitImmediate('', '')}
          >
            {tr('Reset')}
          </button>
        )}
      </div>

      <div className="dm-date-presets" role="group" aria-label={titleLabel}>
        {presets.map((p) => (
          <button
            key={p.key}
            type="button"
            className={`dm-date-preset${p.active ? ' is-active' : ''}`}
            onClick={p.apply}
          >
            {p.label}
          </button>
        ))}
      </div>

      <div className="dm-range-slider">
        <div className="dm-range-track" />
        <div
          className="dm-range-fill"
          style={{
            left: `calc(${(fMin * 100).toFixed(2)}% + ${leftShift}px)`,
            right: `calc(${((1 - fMax) * 100).toFixed(2)}% + ${rightShift}px)`,
          }}
        />
        <input
          type="range"
          className="dm-range-input is-min"
          min="0"
          max={String(SLIDER_STEPS)}
          value={String(posLo)}
          onChange={handleSliderMin}
          style={{ zIndex: posLo > SLIDER_STEPS * 0.85 ? 4 : 2 }}
          aria-label={tr('Period start')}
          aria-valuetext={effFrom || boundsMinIso}
          title={`${tr('Period start')}: ${formatRuDate(effFrom || boundsMinIso)}`}
        />
        <input
          type="range"
          className="dm-range-input is-max"
          min="0"
          max={String(SLIDER_STEPS)}
          value={String(posHi)}
          onChange={handleSliderMax}
          style={{ zIndex: 3 }}
          aria-label={tr('Period end')}
          aria-valuetext={effTo || boundsMaxIso}
          title={`${tr('Period end')}: ${formatRuDate(effTo || boundsMaxIso)}`}
        />
      </div>

      <div className="dm-range-ticks" aria-hidden="true">
        <span className="dm-range-tick is-start">{scaleTicks.startLbl}</span>
        {scaleTicks.interior.map((t) => (
          <span key={t.key} className="dm-range-tick" style={{ left: t.left }}>
            {t.label}
          </span>
        ))}
        <span className="dm-range-tick is-end">{scaleTicks.endLbl}</span>
      </div>

      <div className="dm-date-inputs">
        <label className="dm-date-field">
          <span>{tr('From')}</span>
          <input
            type="date"
            min={boundsMinIso}
            max={boundsMaxIso}
            value={effFrom}
            onChange={handleFromInput}
          />
        </label>
        <label className="dm-date-field">
          <span>{tr('To')}</span>
          <input
            type="date"
            min={boundsMinIso}
            max={boundsMaxIso}
            value={effTo}
            onChange={handleToInput}
          />
        </label>
      </div>
    </div>
  );
});


export default DateRangeFilter;
