import React, { useCallback } from 'react';
import parseRequestParams from 'utils/parseRequestParams';
import { fixPaginationOffset, savePreferenceCookie } from './Dropdown';


const BtnGroup = React.memo(function BtnGroup({
  actions,
  entry_point_id,
  entry_points,
  subj_ids,
  name,
  request_var,
  request_options,
  count,
  selected,
  options = {},
}) {
  const handleOptionClick = useCallback((e, value) => {
    e.preventDefault();
    e.stopPropagation();

    const mergedOptions = fixPaginationOffset(
      { ...(request_options || {}), [request_var]: value },
      count
    );
    actions.selectDropdown(name, value);
    actions.notifyLoadingEntities();

    const params = {
      mart_id: entry_point_id,
      options_obj: mergedOptions,
      subj_ids,
    };
    if (entry_points && entry_points[entry_point_id]) {
      const { options_arr } = parseRequestParams(entry_points[entry_point_id].request_params || []);
      params.options_arr = options_arr;
    }
    actions.getEntities(params);
    savePreferenceCookie(entry_point_id, request_var, value);
  }, [actions, count, entry_point_id, entry_points, name, request_options, request_var, subj_ids]);

  return (
    <div className="ex-btn-group" role="group">
      {Object.keys(options).map((k) => {
        const is_selected = options[k] === selected;
        return (
          <button
            key={k}
            type="button"
            aria-pressed={is_selected ? 'true' : 'false'}
            onClick={(e) => {
              if (!is_selected)
                handleOptionClick(e, k);
            }}
            className={'ex-btn ex-btn-default ' + k + (is_selected ? ' active' : '')}
          >
            <i className="ex-icon-slug" aria-hidden="true"/><span>{options[k]}</span>
          </button>
        );
      })}
    </div>
  );
});

export default BtnGroup;
