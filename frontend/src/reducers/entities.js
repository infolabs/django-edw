import { combineReducers } from 'redux';
import * as dropdownConsts from 'constants/Dropdown';
import * as entityConsts from 'constants/Entities';

/* Entities */

class EntitiesManager {
  constructor(json = {}, request_options = {}) {
    this.objects = this.json2objects(json);
    this.meta = this.json2meta(json, request_options);
    this.loading = false;
    if (json && json.results && json.results.meta)
      this.component = json.results.meta.view_component;
  }

  json2objects(json) {
    return (json && json.results && json.results.objects) || [];
  }

  json2meta(json = {}, request_options = {}) {
    const baseMeta = (json && json.results && json.results.meta) || {};
    return {
      ...baseMeta,
      count: json.count,
      limit: json.limit,
      offset: json.offset,
      next: json.next,
      previous: json.previous,
      request_options: {...(request_options || {})},
    };
  }
}

/* Dropdown */

class Dropdown {
  constructor(options) {
    const defaults = {
      open: false,
      request_var: '',
      selected: '',
      options: {},
    };
    Object.assign(this, defaults, options);
  }
}

class Dropdowns {
  constructor(json) {
    if (!(json && json.results && json.results.meta && json.results.meta.data_mart))
      return;

    const data_mart = json.results.meta.data_mart;

    // Ordering
    const modes = data_mart.ordering_modes || {};
    this.ordering = new Dropdown({
      request_var: 'ordering',
      selected: modes[json.results.meta.ordering],
      options: modes,
    });

    // Limits
    const default_limit = data_mart.limit || 40;
    const max_limit = data_mart.max_limit || null;
    const multipliers = [2, 5, 10, 20];
    const options = {
      [default_limit]: default_limit,
    };
    for (const m of multipliers) {
      const o = default_limit * m;
      if (max_limit && o >= max_limit) {
        options[max_limit] = max_limit;
        break;
      }
      options[o] = o;
    }
    this.limits = new Dropdown({
      request_var: 'limit',
      selected: json.limit,
      options,
    });

    // ViewComponents
    const components = data_mart.view_components || {};
    this.view_components = new Dropdown({
      request_var: 'view_component',
      selected: components[json.results.meta.view_component],
      options: components,
    });
  }

  _cloneWith(mutator) {
    const next = new Dropdowns();
    for (const key of Object.keys(this)) {
      if (this[key] instanceof Dropdown)
        next[key] = new Dropdown({...this[key]});
      else
        next[key] = this[key];
    }
    mutator(next);
    return next;
  }

  toggle(name) {
    const current = this[name];
    if (!current)
      return this;

    return this._cloneWith((next) => {
      const willOpen = !current.open;
      for (const key of Object.keys(next)) {
        if (next[key] instanceof Dropdown)
          next[key].open = false;
      }
      next[name].open = willOpen;
    });
  }

  select(name, selected) {
    const current = this[name];
    if (!current || current.selected === current.options[selected])
      return this;

    return this._cloneWith((next) => {
      next[name].open = false;
      next[name].selected = current.options[selected];
    });
  }

  hide_all() {
    return this._cloneWith((next) => {
      for (const key of Object.keys(next)) {
        if (next[key] instanceof Dropdown)
          next[key].open = false;
      }
    });
  }
}


class Descriptions {
  constructor() {
    this.opened = {};
    this.groups = {};
  }

  _cloneBase() {
    const next = new Descriptions();
    for (const key of Object.keys(this)) {
      if (key !== 'opened' && key !== 'groups')
        next[key] = this[key];
    }
    next.opened = {...this.opened};
    next.groups = {...this.groups};
    return next;
  }

  show(id) {
    const next = this._cloneBase();
    next.opened = {[id]: true};
    return next;
  }

  hide(id) {
    if (!this.opened[id])
      return this;
    const next = this._cloneBase();
    next.opened = {};
    return next;
  }

  load(json) {
    if (!json || json.id == null)
      return this;
    const next = this._cloneBase();
    if (json.extra && json.extra.group_size)
      next.groups[json.id] = json;
    else
      next[json.id] = json;
    return next;
  }
}


export function items(state = new EntitiesManager(), action) {
  switch (action.type) {
    case entityConsts.NOTIFY_LOADING_ENTITIES: {
      if (state.loading)
        return state;
      const next = Object.assign(new EntitiesManager(), state);
      next.loading = true;
      return next;
    }
    case entityConsts.FAIL_LOADING_ENTITIES: {
      if (!state.loading)
        return state;
      const next = Object.assign(new EntitiesManager(), state);
      next.loading = false;
      return next;
    }
    case entityConsts.LOAD_ENTITIES: {
      const newState = new EntitiesManager(action.json, action.request_options);
      if (action.append && newState.meta.offset !== state.meta.offset)
        newState.objects = [...state.objects, ...newState.objects];
      return newState;
    }
    case entityConsts.APPEND_NOT_GROUP_PARAM_TO_META: {
      const next = Object.assign(new EntitiesManager(), state);
      next.meta = {
        ...state.meta,
        request_options: {
          ...((state.meta && state.meta.request_options) || {}),
          not_group: action.not_group,
        },
      };
      return next;
    }
    default:
      return state;
  }
}


export function dropdowns(state = new Dropdowns({}), action) {
  switch (action.type) {
    case entityConsts.LOAD_ENTITIES:
      return new Dropdowns(action.json);
    case dropdownConsts.TOGGLE_DROPDOWN:
      return state.toggle(action.dropdown_name);
    case dropdownConsts.SELECT_DROPDOWN:
      return state.select(action.dropdown_name, action.selected);
    default:
      return state;
  }
}


export function loading(state = false, action) {
  switch (action.type) {
    case entityConsts.NOTIFY_LOADING_ENTITIES:
      return true;
    case entityConsts.LOAD_ENTITIES:
    case entityConsts.FAIL_LOADING_ENTITIES:
      return false;
    default:
      return state;
  }
}


function loadingItems(state = {}, action) {
  switch (action.type) {
    case entityConsts.NOTIFY_LOADING_ENTITY:
      return {...state, [action.id]: true};
    case entityConsts.LOAD_ENTITY_INFO: {
      const id = action.json && action.json.id;
      if (id == null || !state[id])
        return state;
      const next = {...state};
      delete next[id];
      return next;
    }
    case entityConsts.FAIL_LOADING_ENTITY: {
      if (action.id == null || !state[action.id])
        return state;
      const next = {...state};
      delete next[action.id];
      return next;
    }
    default:
      return state;
  }
}


function descriptions(state = new Descriptions(), action) {
  switch (action.type) {
    case entityConsts.SHOW_ENTITY_DESC:
      return state.show(action.entity_id);
    case entityConsts.HIDE_ENTITY_DESC:
      return state.hide(action.entity_id);
    case entityConsts.LOAD_ENTITY_INFO:
      return state.load(action.json);
    default:
      return state;
  }
}

function unexpandedGroupTerms(state = [], action) {
  switch (action.type) {
    case entityConsts.SAVE_UNEXPANDED_GROUP_TERMS:
      return Array.isArray(action.unexpandedGroupTerms)
        ? action.unexpandedGroupTerms.slice()
        : [];
    default:
      return state;
  }
}

const entities = combineReducers({
  items,
  dropdowns,
  descriptions,
  loading,
  loadingItems,
  unexpandedGroupTerms,
});


export default entities;
