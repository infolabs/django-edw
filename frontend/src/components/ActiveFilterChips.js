import React from 'react';
import { useDispatch, useSelector } from 'react-redux';
import {
  resetAllTerms,
  toggleExcludeTerm,
  toggleTerm,
} from '../actions/TermsTreeActions';


const ActiveFilterChips = React.memo(function ActiveFilterChips() {
  const dispatch = useDispatch();
  const tagged = useSelector((state) => state.terms && state.terms.tagged);
  const treeHash = useSelector((state) => (state.terms && state.terms.tree && state.terms.tree.hash) || {});

  if (!tagged)
    return null;

  const chips = [];
  const items = Array.isArray(tagged.items) ? tagged.items : [];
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

  if (!chips.length)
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

  const resetLabel = typeof gettext === 'function'
    ? gettext('Reset all filters')
    : 'Сбросить все фильтры';

  return (
    <div className="dm-active-bar" aria-label={typeof gettext === 'function' ? gettext('Active filters') : 'Активные фильтры'}>
      {chips.map((ch) => (
        <span
          key={`${ch.excluded ? 'neg' : 'pos'}-${ch.id}`}
          className={`dm-chip${ch.excluded ? ' is-excluded' : ''}`}
        >
          <button
            type="button"
            className={`dm-chip-polarity ${ch.excluded ? 'is-exclude' : 'is-include'}`}
            onClick={() => handleFlip(ch)}
            title={ch.excluded ? 'Исключено — нажмите, чтобы включить (✓)' : 'Включено — нажмите, чтобы исключить (−)'}
          >
            {ch.excluded ? '−' : '✓'}
          </button>
          <span className="dm-chip-label">{ch.label}</span>
          <button
            type="button"
            className="dm-chip-rm"
            onClick={() => handleRemove(ch)}
            aria-label={`Удалить фильтр ${ch.label}`}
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
