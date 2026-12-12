import React, { useCallback } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import TermsTree from 'components/TermsTree';
import { toggleFilters } from '../actions/TermsTreeActions';


const Filters = React.memo(function Filters({ entry_points, entry_point_id }) {
  const dispatch = useDispatch();
  const active = useSelector((state) => Boolean(state.terms && state.terms.filters && state.terms.filters.active));

  const handleToggle = useCallback(() => {
    dispatch(toggleFilters());
  }, [dispatch]);

  return (
    <>
      <div className="ex-btn-group visible-xs" role="group">
        <a
          className={'ex-btn ex-btn-default ' + (active ? 'active' : '')}
          onClick={handleToggle}
        >
          <i className="fa fa-filter"/>&nbsp;<span>{gettext('Filters')}</span>
        </a>
        {active && (
          <a className="ex-btn ex-btn-default" onClick={handleToggle}>
            <i className="fa fa-times" aria-hidden="true"/>
          </a>
        )}
      </div>
      <div className={active ? '' : 'hidden-xs'}>
        <TermsTree entry_points={entry_points} entry_point_id={entry_point_id} />
      </div>
    </>
  );
});

export default Filters;
