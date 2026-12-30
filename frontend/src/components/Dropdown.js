import React, { useCallback, useEffect, useRef } from 'react';
import cookie from 'react-cookies';
import cookieKey from '../utils/hashUtils';
import parseRequestParams from 'utils/parseRequestParams';


const COOKIE_TTL_MS = 30 * 24 * 60 * 60 * 1000;

export function fixPaginationOffset(options = {}, total) {
  const next = { ...options };
  const offset = next.offset;
  const limit = next.limit;
  if (total && offset && limit && total < offset + limit)
    next.offset = total - limit - (total % limit);
  return next;
}

export function savePreferenceCookie(entry_point_id, request_var, value) {
  if (typeof document === 'undefined' || !document.location)
    return;
  const key = cookieKey(entry_point_id, document.location.pathname || '/', request_var);
  const expires = new Date(Date.now() + COOKIE_TTL_MS);
  cookie.save(key, encodeURIComponent(value), { path: '/', expires });
}


const Dropdown = React.memo(function Dropdown({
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
  open,
}) {
  const areaRef = useRef(null);

  useEffect(() => {
    if (!open || typeof document === 'undefined' || !document.body)
      return undefined;

    const handleBodyClick = (e) => {
      const area = areaRef.current;
      if (area && !area.contains(e.target)) {
        e.preventDefault();
        e.stopPropagation();
        actions.toggleDropdown(name);
      }
    };

    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        actions.toggleDropdown(name);
      }
    };

    document.body.addEventListener('click', handleBodyClick);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.body.removeEventListener('click', handleBodyClick);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [open, actions, name]);

  const handleSelectedClick = useCallback((e) => {
    e.preventDefault();
    e.stopPropagation();
    actions.toggleDropdown(name);
  }, [actions, name]);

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

  const optionKeys = Object.keys(options).filter((k) => options[k] !== selected);

  return (
    <div className="ex-sort-dropdown" ref={areaRef}>
      <button
        type="button"
        className="ex-btn ex-btn-default"
        aria-haspopup="listbox"
        aria-expanded={open ? 'true' : 'false'}
        onClick={handleSelectedClick}
      >
        <span>{selected}</span><span className="ex-icon-caret-down" aria-hidden="true"/>
      </button>
      <ul
        role="listbox"
        className={open ? 'ex-dropdown-menu2' : 'ex-dropdown-menu2 ex-dropdown-hide'}
      >
        {optionKeys.map((k) => (
          <li key={k} role="option" aria-selected="false">
            <button type="button" className="ex-dropdown-opt" onClick={(e) => handleOptionClick(e, k)}>
              {options[k]}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
});

export default Dropdown;
