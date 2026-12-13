import React, { useCallback } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { getEntities, notifyLoadingEntities } from '../actions/EntitiesActions';
import { setSimilar } from '../utils/locationHash';


const GroupTitle = React.memo(function GroupTitle() {
  const dispatch = useDispatch();
  const alike = useSelector((state) => state.entities?.items?.meta?.alike);
  const similarTo = useSelector((state) => state.entities?.items?.meta?.similar_to);
  const loading = useSelector((state) => Boolean(state.entities?.items?.loading));
  const martId = useSelector((state) => state.entities?.items?.meta?.data_mart?.id);
  const subjIds = useSelector((state) => state.entities?.items?.meta?.subj_ids);
  const requestOptions = useSelector((state) => state.entities?.items?.meta?.request_options);

  const handleResetClick = useCallback(() => {
    const nextOptions = { ...(requestOptions || {}) };
    delete nextOptions.alike;
    delete nextOptions.offset;
    dispatch(notifyLoadingEntities());
    dispatch(getEntities({
      options_obj: nextOptions,
      closeGroup: true,
      mart_id: martId,
      subj_ids: subjIds,
    }));
  }, [dispatch, martId, requestOptions, subjIds]);

  const handleResetSimilarClick = useCallback(() => {
    const nextOptions = { ...(requestOptions || {}) };
    delete nextOptions.similar_to;
    delete nextOptions.like_terms;
    delete nextOptions.mode;
    delete nextOptions.offset;
    if (martId != null)
      setSimilar(martId, '');
    dispatch(notifyLoadingEntities());
    dispatch(getEntities({
      options_obj: nextOptions,
      mart_id: martId,
      subj_ids: subjIds,
    }));
  }, [dispatch, martId, requestOptions, subjIds]);

  if (!alike && !similarTo)
    return null;

  return (
    <span className={loading ? ' ex-state-loading' : ''}>
      {alike && (
        <span className="ex-alike-chip">
          {alike.group_name}
          <i onClick={handleResetClick} className="ex-icon-reset"/>
        </span>
      )}
      {similarTo && (
        <span className="ex-similar-chip">
          {`≈ ${similarTo.entity_name || `#${similarTo.id}`}`}
          <i onClick={handleResetSimilarClick} className="ex-icon-reset"/>
        </span>
      )}
    </span>
  );
});

export default GroupTitle;
