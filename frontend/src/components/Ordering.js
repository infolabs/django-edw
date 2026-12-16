import React, { useMemo } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { bindActionCreators } from 'redux';
import Dropdown from './Dropdown';
import Actions from '../actions/index';
import tr from '../utils/i18n';


const Ordering = React.memo(function Ordering({ entry_points, entry_point_id }) {
  const dispatch = useDispatch();
  const actions = useMemo(() => bindActionCreators(Actions, dispatch), [dispatch]);
  const ordering = useSelector((state) => state.entities?.dropdowns?.ordering);
  const metaRequestOptions = useSelector((state) => state.entities?.items?.meta?.request_options);
  const subjIds = useSelector((state) => state.entities?.items?.meta?.subj_ids);

  const request_options = useMemo(
    () => ({ ...(metaRequestOptions || {}), offset: 0 }),
    [metaRequestOptions]
  );

  if (!ordering || Object.keys(ordering.options || {}).length <= 1)
    return <div/>;

  return (
    <div className="maincol-top__col ex-order-by ex-dropdown ex-state-closed">
      <ul className="ex-inline">
        <li>
          <span>{tr('Sort by')} &nbsp; </span>
        </li>
        <li>
          <Dropdown
            name="ordering"
            entry_points={entry_points}
            entry_point_id={entry_point_id}
            request_var={ordering.request_var}
            request_options={request_options}
            subj_ids={subjIds}
            open={ordering.open}
            actions={actions}
            selected={ordering.selected}
            options={ordering.options}
          />
        </li>
      </ul>
    </div>
  );
});

export default Ordering;
