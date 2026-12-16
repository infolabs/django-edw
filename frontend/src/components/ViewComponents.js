import React, { useMemo } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { bindActionCreators } from 'redux';
import BtnGroup from './BtnGroup';
import Actions from '../actions/index';
import tr from '../utils/i18n';


const ViewComponents = React.memo(function ViewComponents({ entry_point_id, entry_points }) {
  const dispatch = useDispatch();
  const actions = useMemo(() => bindActionCreators(Actions, dispatch), [dispatch]);
  const view_components = useSelector((state) => state.entities?.dropdowns?.view_components);
  const metaRequestOptions = useSelector((state) => state.entities?.items?.meta?.request_options);
  const subjIds = useSelector((state) => state.entities?.items?.meta?.subj_ids);

  const request_options = useMemo(
    () => ({ ...(metaRequestOptions || {}), offset: 0 }),
    [metaRequestOptions]
  );

  if (!view_components || Object.keys(view_components.options || {}).length <= 1)
    return <div/>;

  const values = Object.values(view_components.options);
  let selected = view_components.selected;
  if (values.length && values.indexOf(selected) < 0)
    selected = values[0];

  return (
    <ul className="ex-inline">
      <li>
        <span>{tr('View as')} &nbsp; </span>
      </li>
      <li>
        <BtnGroup
          name="view_components"
          request_var={view_components.request_var}
          entry_point_id={entry_point_id}
          entry_points={entry_points}
          subj_ids={subjIds}
          request_options={request_options}
          open={view_components.open}
          actions={actions}
          selected={selected}
          options={view_components.options}
        />
      </li>
    </ul>
  );
});

export default ViewComponents;
