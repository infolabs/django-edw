import {
  LOAD_ENTITY_INFO,
  NOTIFY_LOADING_ENTITIES,
  NOTIFY_LOADING_ENTITY,
  FAIL_LOADING_ENTITIES,
  FAIL_LOADING_ENTITY,
  LOAD_ENTITIES,
  SHOW_ENTITY_DESC,
  HIDE_ENTITY_DESC,
  APPEND_NOT_GROUP_PARAM_TO_META,
  SAVE_UNEXPANDED_GROUP_TERMS,
} from '../constants/Entities';
import {
  TOGGLE_DROPDOWN,
  SELECT_DROPDOWN,
} from '../constants/Dropdown';
import reCache from '../utils/reCache';
import Singleton from '../utils/singleton';
import getUrl from '../utils/getUrl';
import uniFetch from '../utils/uniFetch';
import compareArrays from '../utils/compareArrays';
import {NATIVE, PLATFORM} from '../constants/Common';
import {getTermsTree} from './TermsTreeActions';
import {LOAD_TERMS_TREE, RELOAD_TERMS_TREE} from '../constants/TermsTree';
import {setAlike, setSimilar} from '../utils/locationHash';


const globalStore = Singleton.getInstance();

// Per-DataMart request tracking (sequence ID + AbortController) prevents
// stale out-of-order responses from overwriting newer filter selections and
// never brick-locks the UI if network requests fail.
const martFetchState = new Map();


function encodeParamValue(val) {
  if (Array.isArray(val))
    return val.map((item) => encodeURIComponent(item)).join(',');
  return encodeURIComponent(val);
}


export function opts2gets(options = {}) {
  let gets = '';
  if (!options || typeof options !== 'object')
    return gets;

  for (const key of Object.keys(options)) {
    const value = options[key];
    if (value === undefined || value === null)
      continue;
    gets += `&${encodeURIComponent(key)}=${encodeParamValue(value)}`;
  }
  return gets;
}


export function optArrToObj(arr = []) {
  const ret = {};
  if (!Array.isArray(arr) || !arr.length)
    return ret;

  for (const arg of arr) {
    if (typeof arg !== 'string')
      continue;
    const eqIdx = arg.indexOf('=');
    if (eqIdx > 0) {
      const key = arg.slice(0, eqIdx).trim();
      const val = arg.slice(eqIdx + 1);
      if (key)
        ret[key] = val;
    }
  }
  return ret;
}


function checkJsonResponse(response) {
  if (!response.ok)
    throw new Error(`HTTP ${response.status}`);
  return response.json();
}


export function resolveEntityDetailUrl(data) {
  if (data && data.url)
    return String(data.url);
  const rawEntityUrl = data && data.entity_url ? String(data.entity_url) : '';
  if (rawEntityUrl && /\/api\//i.test(rawEntityUrl))
    return rawEntityUrl.replace(/\.html$/, '.json');
  if (data && data.id != null) {
    try {
      const named = getUrl('edw:entity-detail', [data.id, 'json']);
      if (named)
        return named;
    } catch (_e) {
      // Fallback to canonical EDW REST detail path when reverse map omits edw:entity-detail
    }
    return `/edw/api/entities/${encodeURIComponent(data.id)}.json`;
  }
  return rawEntityUrl.replace(/\.html$/, '.json');
}


export function getEntityInfo(data, meta = false) {
  const rawUrl = resolveEntityDetailUrl(data);
  if (!rawUrl)
    return () => Promise.resolve();
  let url = reCache(rawUrl);

  if (meta && meta.data_mart) {
    const opts = {
      alike: true,
      data_mart_pk: meta.data_mart.id,
      terms: meta.terms_ids,
      subj: meta.subj_ids,
    };
    url += opts2gets(opts);
  }

  return (dispatch, getState) => {
    if (!data || data.id == null)
      return Promise.resolve();
    if (!getState().entities.loadingItems[data.id]) {
      dispatch(loadingEntity(data.id));
      return uniFetch(url, {
        method: 'get',
        headers: {
          'Accept': 'application/json',
          'Content-Type': 'application/json',
        },
      })
        .then(checkJsonResponse)
        .then((json) => dispatch({type: LOAD_ENTITY_INFO, json}))
        .catch(() => dispatch({type: FAIL_LOADING_ENTITY, id: data.id}));
    }
    return Promise.resolve();
  };
}


const loadingEntity = (id) => (dispatch) => {
  dispatch({type: NOTIFY_LOADING_ENTITY, id});
};


export function getEntities(params) {
  const {mart_id, template_name, unexpandedGroupTerms} = params,
    subj_ids = params.subj_ids || [],
    options_arr = Array.isArray(params.options_arr) ? params.options_arr : [],
    append = Boolean(params.append),
    closeGroup = Boolean(params.closeGroup);

  // Clone caller options so Redux state / caller arguments are never mutated in place.
  let options_obj = {...(params.options_obj || {})};

  if (PLATFORM === NATIVE && !append) {
    const scrollToTop = globalStore.scrollToTop;
    if (scrollToTop)
      scrollToTop();
  }

  return (dispatch, getState) => {
    const stateBefore = getState();
    const treeRootLength = stateBefore?.terms?.tree?.root?.children?.length;

    // Populate initial tagged terms if caller did not explicitly specify terms.
    const tagged = stateBefore?.terms?.tagged?.items || [];
    const optionsFromArr = optArrToObj(options_arr);
    if (treeRootLength && !options_obj.terms && (!optionsFromArr.terms || !optionsFromArr.terms.length))
      options_obj.terms = tagged.slice();

    let url = getUrl('edw:data-mart-entity-list', [mart_id, 'json']);
    if (subj_ids.length)
      url = getUrl('edw:data-mart-entity-by-subject-list', [mart_id, subj_ids, 'json']);
    const isSimilarRequest = Boolean(options_obj.similar_to || optionsFromArr.similar_to || options_obj.like_terms || optionsFromArr.like_terms);
    if (isSimilarRequest)
      url = url.replace(/\/entities(\.json|\/)?$/, '/entities/similar$1');
    url = reCache(url);

    url += opts2gets(options_obj);

    if (options_arr.length)
      url += '&' + options_arr.join('&');

    Object.assign(options_obj, optionsFromArr);

    // Save terms on group expansion (only passed when expandGroup is called).
    if (unexpandedGroupTerms && Array.isArray(unexpandedGroupTerms))
      dispatch({type: SAVE_UNEXPANDED_GROUP_TERMS, unexpandedGroupTerms: unexpandedGroupTerms.slice()});

    // Restore terms on group close; clear saved terms if 'alike' is absent.
    const unexpanded = getState()?.entities?.unexpandedGroupTerms;
    if (unexpanded) {
      if (closeGroup)
        options_obj.terms = unexpanded.slice();
      if (unexpanded.length && !options_obj.alike)
        dispatch({type: SAVE_UNEXPANDED_GROUP_TERMS, unexpandedGroupTerms: []});
    }

    const martKey = `${mart_id}:${template_name || 'data_mart'}`;
    const prevTracker = martFetchState.get(martKey) || {seq: 0, controller: null, inFlight: 0};
    if (!append && prevTracker.controller) {
      try {
        prevTracker.controller.abort();
      } catch (_err) {
        // Ignore abort errors on older environments.
      }
    }
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const seq = prevTracker.seq + 1;
    martFetchState.set(martKey, {
      seq,
      controller,
      inFlight: prevTracker.inFlight + 1,
    });

    const fetchInit = {
      credentials: 'include',
      method: 'get',
      headers: {
        'Accept': 'application/json',
        'Content-Type': 'application/json',
      },
    };
    if (controller)
      fetchInit.signal = controller.signal;

    return uniFetch(url, fetchInit)
      .then(checkJsonResponse)
      .then((json) => {
        const tracker = martFetchState.get(martKey);
        if (tracker) {
          tracker.inFlight = Math.max(0, tracker.inFlight - 1);
          // Ignore stale responses superseded by a newer request on the same DataMart.
          if (!append && tracker.seq !== seq)
            return;
        }

        if (isSimilarRequest && json && Array.isArray(json.results)) {
          const prevMeta = getState()?.entities?.items?.meta || {};
          const rawTerms = Array.isArray(options_obj.terms)
            ? options_obj.terms
            : (typeof options_obj.terms === 'string' && options_obj.terms.length
                ? options_obj.terms.split(',').map((t) => parseInt(t, 10)).filter((n) => !Number.isNaN(n))
                : (prevMeta.terms_ids || []));
          json = {
            count: json.count || json.results.length,
            limit: Number(options_obj.limit) || json.results.length || prevMeta.limit || 20,
            offset: 0,
            next: null,
            previous: null,
            results: {
              meta: {
                ...prevMeta,
                data_mart: prevMeta.data_mart || json.data_mart,
                terms_ids: rawTerms,
                similar_to: json.source_entity || (options_obj.similar_to ? {id: Number(options_obj.similar_to)} : null),
                similarity_mode: json.mode || 'similarity',
                query_profile: json.query_profile || null,
              },
              objects: json.results.map((entry) => ({
                ...(entry.entity || {}),
                similarity: entry.similarity || null,
              })),
            },
          };
        }

        const responseMeta = json?.results?.meta;
        if (!responseMeta || !responseMeta.data_mart)
          return;

        const state = getState(),
          stateRootLength = state?.terms?.tree?.root?.children?.length,
          stateMeta = state?.entities?.items?.meta,
          stateDataMartId = stateMeta?.data_mart?.id,
          responseDataMartId = responseMeta.data_mart.id,
          stateMetaOrdering = stateMeta?.ordering,
          responseMetaOrdering = responseMeta.ordering,
          stateMetaViewComponent = stateMeta?.view_component,
          responseMetaViewComponent = responseMeta.view_component,
          stateMetaGroupTermsIds = stateMeta?.alike?.group_terms_ids || [],
          responseMetaGroupTermsIds = responseMeta.alike?.group_terms_ids || [];

        if (!compareArrays(stateMetaGroupTermsIds, responseMetaGroupTermsIds)) {
          if (responseMetaGroupTermsIds.length || closeGroup) {
            const extraTerms = Array.isArray(options_obj.terms)
              ? options_obj.terms
              : (options_obj.terms != null ? [options_obj.terms] : []);
            const comboTerms = responseMetaGroupTermsIds.concat(extraTerms);
            dispatch(getTermsTree(LOAD_TERMS_TREE, mart_id, comboTerms));
          } else {
            dispatch(getTermsTree(RELOAD_TERMS_TREE, mart_id, stateMetaGroupTermsIds));
          }
        } else if (
          (!tracker || tracker.inFlight === 0) &&
          stateMetaOrdering === responseMetaOrdering &&
          stateMetaViewComponent === responseMetaViewComponent &&
          stateDataMartId === responseDataMartId &&
          stateRootLength
        ) {
          const stateTerms = state.terms.tagged.items,
            responseTerms = responseMeta.terms_ids || [];

          if (!compareArrays(stateTerms, responseTerms)) {
            const retryParams = {
              ...params,
              options_obj: {
                ...options_obj,
                terms: stateTerms.slice(),
              },
            };
            dispatch(getEntities(retryParams));
            return;
          }
        }

        if (PLATFORM === NATIVE) {
          if (!globalStore.initial_entities)
            globalStore.initial_entities = {};

          const martId = template_name === 'related' ? `${mart_id}_rel` : mart_id;

          if (!Object.prototype.hasOwnProperty.call(globalStore.initial_entities, martId)) {
            globalStore.initial_entities[martId] = {
              ...json,
              notifyLoadingEntities: () => dispatch(notifyLoadingEntities()),
              getEntities: () => dispatch(getEntities({
                mart_id,
                subj_ids,
                options_obj: {...options_obj, offset: 0},
                options_arr,
                template_name,
              })),
            };
          } else {
            globalStore.initial_entities[martId] = {
              ...globalStore.initial_entities[martId],
              ...json,
            };
          }
        } else if (!responseMetaGroupTermsIds.length) {
          setAlike(mart_id, '');
          if (!isSimilarRequest)
            setSimilar(mart_id, '');
        }

        if (!isSimilarRequest && json?.results?.meta && json.results.meta.similar_to) {
          json = {
            ...json,
            results: {
              ...json.results,
              meta: {
                ...json.results.meta,
                similar_to: null,
                similarity_mode: null,
                query_profile: null,
              },
            },
          };
        }

        dispatch({type: LOAD_ENTITIES, request_options: options_obj, json, append});
      })
      .catch((err) => {
        const tracker = martFetchState.get(martKey);
        if (tracker)
          tracker.inFlight = Math.max(0, tracker.inFlight - 1);
        if (err && err.name === 'AbortError')
          return;
        dispatch({type: FAIL_LOADING_ENTITIES});
      });
  };
}


export function readEntities(params) {
  const {mart_id} = params,
    options_obj = {...(params.options_obj || {})},
    options_arr = params.options_arr || [];

  if (globalStore.initial_entities && globalStore.initial_entities[mart_id]) {
    const options_obj2 = optArrToObj(options_arr);
    const cached = globalStore.initial_entities[mart_id];
    const json = {
      ...cached,
      results: {
        ...(cached.results || {}),
        meta: {
          ...((cached.results && cached.results.meta) || {}),
          ...options_obj,
          ...options_obj2,
        },
      },
    };

    return (dispatch) => {
      dispatch({type: LOAD_ENTITIES, json, request_options: options_obj});
    };
  }
  return getEntities(params);
}


export function expandGroup(item_id, meta) {
  const mart_id = meta.data_mart.id,
    subj_ids = meta.subj_ids;
  const request_options = {
    ...(meta.request_options || {}),
    alike: item_id,
  };
  delete request_options.offset;
  delete request_options.limit;
  setAlike(mart_id, item_id);
  const params = {
    options_obj: request_options,
    mart_id,
    subj_ids,
    unexpandedGroupTerms: Array.isArray(request_options.terms)
      ? request_options.terms.slice()
      : request_options.terms,
  };
  return getEntities(params);
}


export function findSimilar(item_id, meta, mode = 'similarity') {
  const mart_id = meta.data_mart.id,
    subj_ids = meta.subj_ids;
  const request_options = {
    ...(meta.request_options || {}),
    similar_to: item_id,
    mode,
  };
  delete request_options.offset;
  delete request_options.alike;
  setSimilar(mart_id, item_id);
  return getEntities({
    options_obj: request_options,
    mart_id,
    subj_ids,
  });
}


export const showDescription = (entity_id = null) => (dispatch) => {
  dispatch({type: SHOW_ENTITY_DESC, entity_id});
};

export const hideDescription = (entity_id = null) => (dispatch) => {
  dispatch({type: HIDE_ENTITY_DESC, entity_id});
};

export const toggleDropdown = (dropdown_name = '') => (dispatch) => {
  dispatch({type: TOGGLE_DROPDOWN, dropdown_name});
};

export const selectDropdown = (dropdown_name = '', selected = '') => (dispatch) => {
  dispatch({type: SELECT_DROPDOWN, dropdown_name, selected});
};

export const notifyLoadingEntities = () => (dispatch) => {
  dispatch({type: NOTIFY_LOADING_ENTITIES});
};

export const setEntitiesNotGroup = (not_group) => (dispatch) => {
  dispatch({type: APPEND_NOT_GROUP_PARAM_TO_META, not_group});
};
