import React, { useCallback, useMemo } from 'react';
import parseRequestParams from 'utils/parseRequestParams';


function sortEntryPointKeys(entry_points) {
  const keys = Object.keys(entry_points || {});
  const hasExplicitOrder = keys.some((k) => entry_points[k] && entry_points[k].order != null);
  if (!hasExplicitOrder)
    return keys;

  return keys
    .map((key, index) => ({
      key,
      index,
      order: entry_points[key] && entry_points[key].order != null
        ? Number(entry_points[key].order)
        : Number.POSITIVE_INFINITY,
    }))
    .sort((a, b) => (a.order !== b.order ? a.order - b.order : a.index - b.index))
    .map((entry) => entry.key);
}


const DataMartsList = React.memo(function DataMartsList({ entry_points, entry_point_id, actions }) {
  const orderedKeys = useMemo(() => sortEntryPointKeys(entry_points), [entry_points]);

  const changeDataMart = useCallback((mart_id) => {
    const rawParams = (entry_points[mart_id] && entry_points[mart_id].request_params) || [];
    actions.changeActiveDataMart(mart_id);

    const { term_ids, subj_ids, limit, options_arr } = parseRequestParams(rawParams);

    actions.notifyLoadingTerms();
    actions.loadTree(mart_id, term_ids);

    const request_options = {
      terms: term_ids,
      offset: 0,
    };
    if (limit > -1)
      request_options.limit = limit;

    actions.notifyLoadingEntities();
    actions.getEntities({
      options_obj: request_options,
      mart_id,
      subj_ids,
      options_arr,
    });
  }, [entry_points, actions]);

  if (!entry_points || orderedKeys.length <= 1)
    return null;

  const activeIdStr = String(entry_point_id);

  return (
    <div>
      <ul className="datamart-list">
        {orderedKeys.map((martKey) => {
          const item = entry_points[martKey] || {};
          const active = String(martKey) === activeIdStr;

          return (
            <li
              key={`datamart-list_${martKey}`}
              className={active ? 'active' : ''}
            >
              {active ? (
                item.url ? (
                  <a href={item.url} aria-current="page"><span>{item.name}</span></a>
                ) : (
                  <span aria-current="true">{item.name}</span>
                )
              ) : (
                <button
                  type="button"
                  className="datamart-list__btn"
                  onClick={() => changeDataMart(martKey)}
                >
                  <span>{item.name}</span>
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
});

export default DataMartsList;
