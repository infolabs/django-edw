import React from 'react';
import { useDispatch, useSelector } from 'react-redux';
import {
  resetAllTerms,
  setDateRange,
  toggleExcludeTerm,
  toggleTerm,
} from '../actions/TermsTreeActions';
import { formatRuDate } from './DateRangeFilter';
import tr from '../utils/i18n';


const ActiveFilterChips = React.memo(function ActiveFilterChips() {
  const dispatch = useDispatch();
  const tagged = useSelector((state) => state.terms && state.terms.tagged);
  const dateRange = useSelector((state) => (state.terms && state.terms.dateRange) || {});
  const treeHash = useSelector((state) => (state.terms && state.terms.tree && state.terms.tree.hash) || {});

  if (!tagged && !dateRange.dateFrom && !dateRange.dateTo)
    return null;

  const chips = [];
  const hasDateRange = Boolean(dateRange.dateFrom || dateRange.dateTo);
  let dateLabel = '';
  if (hasDateRange) {
    if (dateRange.dateFrom && dateRange.dateTo)
      dateLabel = `${tr('Period')}: ${formatRuDate(dateRange.dateFrom)} — ${formatRuDate(dateRange.dateTo)}`;
    else if (dateRange.dateFrom)
      dateLabel = `${tr('Period')}: ${tr('From').toLowerCase()} ${formatRuDate(dateRange.dateFrom)}`;
    else
      dateLabel = `${tr('Period')}: ${tr('To').toLowerCase()} ${formatRuDate(dateRange.dateTo)}`;
  }

  const items = (tagged && Array.isArray(tagged.items)) ? tagged.items : [];
  for (const signedId of items) {
    const absId = Math.abs(Number(signedId));
    if (!absId)
      continue;
    const node = treeHash[absId];
    if (signedId < 0) {
      chips.push({
        id: absId,
        excluded: true,
        node,
        label: node ? node.name : `#${absId}`,
      });
    } else if (
      node &&
      node.isVisible &&
      node.isVisible() &&
      !node.isLimbOrAnd() &&
      !(tagged.baseline && tagged.baseline[absId]) &&
      Boolean(tagged[absId])
    ) {
      chips.push({
        id: absId,
        excluded: false,
        node,
        label: node.name,
      });
    }
  }

  if (!chips.length && !hasDateRange)
    return null;

  const handleFlip = (chip) => {
    if (!chip.node)
      return;
    if (chip.excluded) {
      // Clear exclusion, then tag positive
      dispatch(toggleExcludeTerm(chip.node));
      dispatch(toggleTerm(chip.node));
    } else {
      dispatch(toggleExcludeTerm(chip.node));
    }
  };

  const handleRemove = (chip) => {
    if (!chip.node)
      return;
    if (chip.excluded) {
      dispatch(toggleExcludeTerm(chip.node));
    } else {
      dispatch(toggleTerm(chip.node));
    }
  };

  const handleResetAll = () => {
    dispatch(resetAllTerms());
  };

  const resetLabel = tr('Reset all filters');

  return (
    <div className="dm-active-bar" role="region" aria-label={tr('Active filters')}>
      {hasDateRange && (
        <span className="dm-chip is-date-chip">
          <span className="dm-chip-label">{dateLabel}</span>
          <button
            type="button"
            className="dm-chip-rm"
            onClick={() => dispatch(setDateRange('', ''))}
            aria-label={`${tr('Reset')}: ${dateLabel}`}
          >
            ×
          </button>
        </span>
      )}
      {chips.map((ch) => (
        <span
          key={`${ch.excluded ? 'neg' : 'pos'}-${ch.id}`}
          className={`dm-chip${ch.excluded ? ' is-excluded' : ''}`}
        >
          <button
            type="button"
            className={`dm-chip-polarity ${ch.excluded ? 'is-exclude' : 'is-include'}`}
            onClick={() => handleFlip(ch)}
            title={ch.excluded ? tr('Excluded — click to include (✓)') : tr('Included — click to exclude (−)')}
            aria-label={`${ch.excluded ? tr('Excluded — click to include (✓)') : tr('Included — click to exclude (−)')}: ${ch.label}`}
          >
            {ch.excluded ? '−' : '✓'}
          </button>
          <span className="dm-chip-label">{ch.label}</span>
          <button
            type="button"
            className="dm-chip-rm"
            onClick={() => handleRemove(ch)}
            aria-label={`${tr('Remove filter')}: ${ch.label}`}
          >
            ×
          </button>
        </span>
      ))}
      <button type="button" className="dm-reset-all" onClick={handleResetAll}>
        {resetLabel}
      </button>
    </div>
  );
});


export default ActiveFilterChips;
