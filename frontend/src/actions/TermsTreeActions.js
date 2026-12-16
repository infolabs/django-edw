import {
  LOAD_TERM,
  LOAD_TERMS_TREE,
  RELOAD_TERMS_TREE,
  TOGGLE_FILTERS,
  TOGGLE_TERM,
  TOGGLE_EXCLUDE_TERM,
  TOGGLE_EXPAND_TERM,
  RESET_TERM,
  RESET_BRANCH,
  RESET_ALL_TERMS,
  SET_TREE_FILTER_QUERY,
  SET_DATE_RANGE,
  SHOW_INFO,
  HIDE_INFO,
  NOTIFY_LOADING_TERMS,
  FAIL_LOADING_TERMS,
  SET_PREV_TAGGED_ITEMS,
} from '../constants/TermsTree';
import reCache from '../utils/reCache';
import Singleton from '../utils/singleton';
import getUrl from '../utils/getUrl';
import uniFetch from '../utils/uniFetch';


const inFlightTermUrls = new Set();

function checkJsonResponse(response) {
  if (!response.ok)
    throw new Error(`HTTP ${response.status}`);
  return response.json();
}


export const getTermsTree = (type, mart_id, selected = [], excludedIds = []) => (dispatch) => {
  let url = getUrl('edw:data-mart-term-tree', [mart_id, 'json']);
  url = reCache(url);

  if (Array.isArray(selected) && selected.length > 0)
    url += '&selected=' + selected.map((item) => encodeURIComponent(item)).join(',');

  return uniFetch(url, {
    credentials: 'include',
    method: 'get',
    headers: {
      'Accept': 'application/json',
      'Content-Type': 'application/json',
    },
  })
    .then(checkJsonResponse)
    .then((json) => {
      dispatch({type, json, excludedIds});
    })
    .catch(() => {
      dispatch({type: FAIL_LOADING_TERMS});
    });
};


export const getTerm = (url) => (dispatch) => {
  if (!url || inFlightTermUrls.has(url))
    return Promise.resolve();

  inFlightTermUrls.add(url);
  return uniFetch(reCache(url), {
    credentials: 'include',
    method: 'get',
    headers: {
      'Accept': 'application/json',
      'Content-Type': 'application/json',
    },
  })
    .then(checkJsonResponse)
    .then((json) => {
      dispatch({type: LOAD_TERM, json});
    })
    .catch(() => null)
    .finally(() => {
      inFlightTermUrls.delete(url);
    });
};


export const notifyLoadingTerms = () => (dispatch) => {
  dispatch({type: NOTIFY_LOADING_TERMS});
};


export const loadTree = (mart_id, selected = [], excludedIds = []) => {
  return getTermsTree(LOAD_TERMS_TREE, mart_id, selected, excludedIds);
};


export const reloadTree = (mart_id, selected = [], excludedIds = []) => {
  return getTermsTree(RELOAD_TERMS_TREE, mart_id, selected, excludedIds);
};


export function readTree(mart_id, selected = []) {
  const type = LOAD_TERMS_TREE;

  const globalStore = Singleton.getInstance();
  if (globalStore.initial_trees && globalStore.initial_trees[mart_id]) {
    const json = globalStore.initial_trees[mart_id];
    return (dispatch) => {
      dispatch({type, json});
    };
  }
  return getTermsTree(type, mart_id, selected);
}


export const toggleFilters = () => (dispatch) => {
  dispatch({type: TOGGLE_FILTERS});
};


export const toggleTerm = (term = {}) => (dispatch) => {
  dispatch({type: TOGGLE_TERM, term});
};


export const toggleExcludeTerm = (term = {}) => (dispatch) => {
  dispatch({type: TOGGLE_EXCLUDE_TERM, term});
};


export const toggleExpandTerm = (term = {}) => (dispatch) => {
  dispatch({type: TOGGLE_EXPAND_TERM, term});
};


export const resetTerm = (term = {}) => (dispatch) => {
  dispatch({type: RESET_TERM, term});
};

export const resetBranch = (term = {}) => (dispatch) => {
  dispatch({type: RESET_BRANCH, term});
};


export const resetAllTerms = () => (dispatch) => {
  dispatch({type: RESET_ALL_TERMS});
};


export const setTreeFilterQuery = (query = '') => (dispatch) => {
  dispatch({type: SET_TREE_FILTER_QUERY, query});
};


export const setDateRange = (dateFrom = '', dateTo = '') => (dispatch) => {
  dispatch({
    type: SET_DATE_RANGE,
    dateFrom: String(dateFrom || '').trim(),
    dateTo: String(dateTo || '').trim(),
  });
};


export const showInfo = (term = {}) => (dispatch) => {
  dispatch({type: SHOW_INFO, term});
};


export const hideInfo = (term = {}) => (dispatch) => {
  dispatch({type: HIDE_INFO, term});
};


export const setPrevTaggedItems = () => (dispatch) => {
  dispatch({type: SET_PREV_TAGGED_ITEMS});
};
