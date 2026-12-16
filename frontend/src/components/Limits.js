import React, { useMemo } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { bindActionCreators } from 'redux';
import Dropdown from './Dropdown';
import Actions from '../actions/index';
import tr from '../utils/i18n';


const Limits = React.memo(function Limits({ entry_point_id, entry_points }) {
  const dispatch = useDispatch();
  const actions = useMemo(() => bindActionCreators(Actions, dispatch), [dispatch]);
  const limits = useSelector((state) => state.entities?.dropdowns?.limits);
  const count = useSelector((state) => state.entities?.items?.meta?.count);
  const metaSelected = useSelector((state) => state.entities?.items?.meta?.selected);
  const requestOptions = useSelector((state) => state.entities?.items?.meta?.request_options);
  const subjIds = useSelector((state) => state.entities?.items?.meta?.subj_ids);

  if (!count || count <= 1 || !limits || !limits.options)
    return <div/>;

  const limit_options = {};
  let max_opt_value = 0;
  let max_value = 0;

  for (const key of Object.keys(limits.options)) {
    const value = limits.options[key];
    max_opt_value = value > max_opt_value ? value : max_opt_value;
    if (count < max_opt_value)
      break;

    if (key === metaSelected || value <= count) {
      max_value = value > max_value ? value : max_value;
      limit_options[key] = value;
    }
  }

  if (max_value < count && count < max_opt_value)
    limit_options[max_opt_value] = tr('All');

  if (Object.keys(limit_options).length <= 1)
    return <div/>;

  const selectedLabel = limits.selected >= max_opt_value ? tr('All') : limits.selected;

  return (
    <div className="maincol-top__col ex-howmany-items ex-dropdown ex-state-closed">
      <ul className="ex-inline">
        <li>
          <span>{tr('Quantity')} &nbsp; </span>
        </li>
        <li>
          <Dropdown
            name="limits"
            entry_points={entry_points}
            entry_point_id={entry_point_id}
            request_var={limits.request_var}
            request_options={requestOptions}
            subj_ids={subjIds}
            open={limits.open}
            actions={actions}
            selected={selectedLabel}
            count={count}
            options={limit_options}
          />
        </li>
      </ul>
    </div>
  );
});

export default Limits;
