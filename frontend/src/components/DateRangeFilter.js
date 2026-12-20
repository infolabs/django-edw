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


export function resolveDateFilterMode({
  component_attrs,
  dataMartMeta,
  hideSidebar = false,
  treeHasCalendar = false,
} = {}) {
  const rawVal = component_attrs && component_attrs['data-date-filter'];
  const norm = rawVal === undefined || rawVal === null ? '' : String(rawVal).trim().toLowerCase();
  const viewClsTokens = String((dataMartMeta && dataMartMeta.view_class) || '')
    .split(/\s+/)
    .filter(Boolean);

  if (norm === 'false' || norm === 'off' || norm === 'none' || viewClsTokens.includes('no-date-filter'))
    return 'off';
  if (norm === 'toolbar' || viewClsTokens.includes('date-toolbar'))
    return 'toolbar';
  if (norm === 'sidebar' || viewClsTokens.includes('date-sidebar'))
    return hideSidebar ? 'toolbar' : 'sidebar';
  if (
    norm === 'true' ||
    norm === 'auto' ||
    viewClsTokens.includes('date-range-filter') ||
    Boolean(treeHasCalendar)
  ) {
    return hideSidebar ? 'toolbar' : 'sidebar';
  }
  return 'off';
}


const DateRangeFilter = React.memo(function DateRangeFilter({
  dateBounds,
  dateFrom = '',
  dateTo = '',
  onChange,
  layout = 'sidebar',
  labelOverride = '',
  showHistogram = true,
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

  const [yearsExpanded, setYearsExpanded] = useState(false);

  const titleLabel = (labelOverride && String(labelOverride).trim())
    || (dateBounds && dateBounds.label)
    || tr('Period');
  const hasSelection = Boolean(effFrom || effTo);
  const isToolbar = layout === 'toolbar';

  const yearItems = useMemo(() => {
    const rawYears = (dateBounds && Array.isArray(dateBounds.years)) ? dateBounds.years : [];
    if (rawYears.length < 2)
      return [];
    return rawYears
      .filter((y) => y && Number.isFinite(Number(y.year)) && Number(y.count) > 0)
      .map((y) => {
        const yr = Number(y.year);
        const fullFrom = `${yr}-01-01`;
        const fullTo = `${yr}-12-31`;
        const clampedFrom = fullFrom < boundsMinIso ? boundsMinIso : fullFrom;
        const clampedTo = fullTo > boundsMaxIso ? boundsMaxIso : fullTo;
        const isActive = Boolean(
          effFrom && effTo && (
            (effFrom === fullFrom && effTo === fullTo) ||
            (effFrom === clampedFrom && effTo === clampedTo)
          )
        );
        return {
          year: yr,
          count: Number(y.count),
          isActive,
          toggle: () => {
            if (isActive)
              commitImmediate('', '');
            else
              commitImmediate(fullFrom, fullTo);
          },
        };
      });
  }, [boundsMaxIso, boundsMinIso, commitImmediate, dateBounds, effFrom, effTo]);

  const maxVisibleYears = isToolbar ? 8 : 5;
  const visibleYears = yearsExpanded ? yearItems : yearItems.slice(0, maxVisibleYears);
  const hiddenYearsCount = Math.max(0, yearItems.length - maxVisibleYears);

  const histogramBars = useMemo(() => {
    if (!showHistogram)
      return [];
    const rawHist = (dateBounds && Array.isArray(dateBounds.histogram)) ? dateBounds.histogram : [];
    if (rawHist.length < 2)
      return [];
    let maxCnt = 0;
    for (const b of rawHist) {
      const c = Number(b && b.count) || 0;
      if (c > maxCnt)
        maxCnt = c;
    }
    if (maxCnt <= 0)
      return [];
    return rawHist.map((b, idx) => {
      const cnt = Math.max(0, Number(b && b.count) || 0);
      const bFrom = (b && b.from) || '';
      const bTo = (b && b.to) || '';
      const lbl = (b && b.label) || bFrom;
      const heightPct = cnt > 0 ? Math.max(20, Math.round(Math.sqrt(cnt / maxCnt) * 100)) : 8;
      const inRange = (!effFrom || !bTo || bTo >= effFrom) && (!effTo || !bFrom || bFrom <= effTo);
      const isExact = Boolean(effFrom && effTo && effFrom === bFrom && effTo === bTo);
      return {
        key: `${bFrom}-${idx}`,
        from: bFrom,
        to: bTo,
        label: lbl,
        count: cnt,
        heightPct,
        inRange,
        isExact,
        onClick: () => {
          if (cnt <= 0 || !bFrom || !bTo)
            return;
          if (isExact)
            commitImmediate('', '');
          else
            commitImmediate(bFrom, bTo);
        },
      };
    });
  }, [commitImmediate, dateBounds, effFrom, effTo, showHistogram]);

  return (
    <div className={`dm-date-filter${isToolbar ? ' dm-date-filter--toolbar' : ''}`}>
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

      <div className="dm-date-controls-grid">
        <div className="dm-date-quick-col">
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

          {visibleYears.length > 0 && (
            <div className="dm-date-years" role="group" aria-label={tr('By year')}>
              {visibleYears.map((y) => (
                <button
                  key={y.year}
                  type="button"
                  className={`dm-date-year-chip${y.isActive ? ' is-active' : ''}`}
                  onClick={y.toggle}
                  title={`${y.year}: ${y.count}`}
                >
                  <span>{y.year}</span>
                  <small className="dm-date-year-count">{y.count}</small>
                </button>
              ))}
              {hiddenYearsCount > 0 && (
                <button
                  type="button"
                  className="dm-date-year-more"
                  onClick={() => setYearsExpanded((v) => !v)}
                >
                  {yearsExpanded ? tr('Collapse years') : `+${hiddenYearsCount}`}
                </button>
              )}
            </div>
          )}
        </div>

        <div className="dm-date-timeline-col">
          {histogramBars.length > 0 && (
            <div className="dm-date-histogram" role="group" aria-label={tr('Timeline')}>
              {histogramBars.map((bar) => (
                <button
                  key={bar.key}
                  type="button"
                  disabled={bar.count <= 0}
                  className={
                    `dm-date-hist-bar${bar.inRange ? ' is-in-range' : ''}` +
                    `${bar.isExact ? ' is-exact' : ''}` +
                    `${bar.count <= 0 ? ' is-empty' : ''}`
                  }
                  onClick={bar.onClick}
                  title={`${bar.label}: ${bar.count}`}
                  aria-label={`${bar.label}: ${bar.count}`}
                >
                  <span
                    className="dm-date-hist-fill"
                    style={{ height: `${bar.heightPct}%` }}
                  />
                </button>
              ))}
            </div>
          )}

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
    </div>
  );
});


export default DateRangeFilter;
