import React, { useCallback } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import TermsTree from 'components/TermsTree';
import { toggleFilters } from '../actions/TermsTreeActions';
import tr from '../utils/i18n';


const Filters = React.memo(function Filters({ entry_points, entry_point_id, component_attrs }) {
  const dispatch = useDispatch();
  const active = useSelector((state) => Boolean(state.terms && state.terms.filters && state.terms.filters.active));
  const activeCount = useSelector((state) => {
    const tagged = state.terms && state.terms.tagged;
    const dateRange = (state.terms && state.terms.dateRange) || {};
    const hash = (state.terms && state.terms.tree && state.terms.tree.hash) || {};
    let count = (dateRange.dateFrom || dateRange.dateTo) ? 1 : 0;
    if (!tagged || !Array.isArray(tagged.items))
      return count;
    for (const signedId of tagged.items) {
      const absId = Math.abs(Number(signedId));
      if (!absId) continue;
      if (signedId < 0) {
        count += 1;
      } else {
        const node = hash[absId];
        if (node && node.isVisible && node.isVisible() && !node.isLimbOrAnd() && !(tagged.baseline && tagged.baseline[absId]) && Boolean(tagged[absId]))
          count += 1;
      }
    }
    return count;
  });

  const handleToggle = useCallback(() => {
    dispatch(toggleFilters());
  }, [dispatch]);

  return (
    <>
      <div className="ex-btn-group visible-xs ex-filters-mobile-bar d-md-none" role="group">
        <button
          type="button"
          aria-expanded={active ? 'true' : 'false'}
          className={'ex-btn ex-btn-default ' + (active ? 'active' : '')}
          onClick={handleToggle}
        >
          <i className="fa fa-filter" aria-hidden="true"/>&nbsp;
          <span>{tr('Filters')}{activeCount > 0 ? ` (${activeCount})` : ''}</span>
        </button>
        {active && (
          <button
            type="button"
            className="ex-btn ex-btn-default"
            onClick={handleToggle}
            aria-label={tr('Close filters')}
          >
            <i className="fa fa-times" aria-hidden="true"/>
          </button>
        )}
      </div>
      <div className={active ? 'ex-filters-drawer is-open' : 'hidden-xs ex-filters-drawer d-none d-md-block'}>
        <TermsTree entry_points={entry_points} entry_point_id={entry_point_id} component_attrs={component_attrs} />
      </div>
    </>
  );
});

export default Filters;
