import { connect } from 'react-redux';
import { bindActionCreators } from 'redux';
import React, { Component } from 'react';
import Scroll from 'react-scroll';
import Actions from '../actions/index';
import cookie from 'react-cookies';
import List from 'components/BaseEntities/List';
import Tile from 'components/BaseEntities/Tile';
import Map from 'components/BaseEntities/Map';
import YMap from 'components/BaseEntities/YMap';
import EntitiesSkeleton from 'components/EntitiesSkeleton';
import parseRequestParams from 'utils/parseRequestParams';
import cookieKey from '../utils/hashUtils';
import { getDatamartsData, resolveInitialDateRange } from '../utils/locationHash';


function safeDecodeCookie(raw) {
  if (typeof raw !== 'string')
    return raw;
  try {
    return decodeURIComponent(raw);
  } catch (_err) {
    try {
      return decodeURI(raw);
    } catch (_err2) {
      return raw;
    }
  }
}


class BaseEntities extends Component {
  state = {
    initialized: false,
  };

  setTemplateRef = (component) => {
    this.templates_instance = component;
  };

  getAreaNode() {
    const instance = this.templates_instance;
    return instance && typeof instance.getAreaNode === 'function' ? instance.getAreaNode() : null;
  }

  static getTemplates() {
    return {
      tile: Tile,
      list: List,
      map: Map,
      ymap: YMap,
    };
  }

  _resolveTemplates() {
    if (!this.templates) {
      const getTemplates = this.props.getTemplates || this.constructor.getTemplates || BaseEntities.getTemplates;
      this.templates = getTemplates();
    }
    return this.templates;
  }

  getCookiePreferences() {
    if (typeof document === 'undefined' || !document.location)
      return {};
    const { entry_point_id } = this.props,
      cookie_data = cookie.loadAll() || {},
      prefix = cookieKey(entry_point_id, document.location.pathname || '/', '');

    const preferences = {};
    for (const k of Object.keys(cookie_data)) {
      if (k.startsWith(prefix)) {
        const meta_key = k.slice(prefix.length);
        preferences[meta_key] = safeDecodeCookie(cookie_data[k]);
      }
    }

    return preferences;
  }

  componentDidMount() {
    this._resolveTemplates();

    const { entry_points, entry_point_id, items, hasTermsTree } = this.props;
    const entry = (entry_points && entry_points[entry_point_id]) || {};
    const { term_ids, subj_ids, limit, options_arr } = parseRequestParams(entry.request_params || []);

    const request_options = {
      ...((items && items.meta && items.meta.request_options) || {}),
    };

    if (limit > -1)
      request_options.limit = limit;

    if (term_ids.length)
      request_options.terms = term_ids;

    Object.assign(request_options, this.getCookiePreferences());

    this.props.actions.notifyLoadingEntities();

    const dataMartHashData = getDatamartsData()[entry_point_id];
    const initDate = resolveInitialDateRange(entry_point_id);
    const hasHashDate = Boolean(initDate && (initDate.date_from || initDate.date_to));
    if (hasHashDate) {
      if (initDate.date_from)
        request_options.date_from = initDate.date_from;
      if (initDate.date_to)
        request_options.date_to = initDate.date_to;
    }

    if (dataMartHashData?.similar_to) {
      request_options.similar_to = dataMartHashData.similar_to;
      this.props.actions.getEntities({
        mart_id: entry_point_id,
        options_obj: request_options,
        subj_ids,
        options_arr,
      });
      return;
    }

    if (hasHashDate) {
      if (dataMartHashData?.offset)
        request_options.offset = dataMartHashData.offset;
      this.props.actions.getEntities({
        mart_id: entry_point_id,
        options_obj: request_options,
        subj_ids,
        options_arr,
      });
      return;
    }

    if (!hasTermsTree) {
      if (dataMartHashData?.offset && dataMartHashData.offset !== request_options.offset) {
        request_options.offset = dataMartHashData.offset;
        this.props.actions.getEntities({
          mart_id: entry_point_id,
          options_obj: request_options,
          subj_ids,
          options_arr,
        });
        return;
      }
    }

    this.props.actions.readEntities({
      mart_id: entry_point_id,
      options_obj: request_options,
      subj_ids,
      options_arr,
    });
  }

  componentDidUpdate(prevProps) {
    const { items, entry_point_id } = this.props;
    const { meta } = items;

    if (!items.loading && prevProps.items.loading) {
      const dataMartData = getDatamartsData()[entry_point_id];
      const { initialized } = this.state,
        area = this.getAreaNode();

      if (dataMartData?.alike && !meta.alike?.id) {
        this.props.actions.notifyLoadingEntities();
        this.props.actions.expandGroup(dataMartData.alike, meta);
      }

      if (initialized && area && typeof document !== 'undefined' && document.body && typeof window !== 'undefined') {
        const areaRect = area.getBoundingClientRect(),
          bodyRect = document.body.getBoundingClientRect(),
          areaOffsetTop = areaRect.top - bodyRect.top,
          screenHeight = window.innerHeight;

        if ((areaRect.top < 0 && areaRect.top < 0.667 * (screenHeight - areaRect.height)) || areaRect.top > screenHeight) {
          const dY = Math.min(Math.round(0.25 * screenHeight), Math.abs(areaRect.top));

          Scroll.animateScroll.scrollTo(areaOffsetTop - dY, {
            duration: 700,
            delay: 200,
            smooth: true,
          });
        }
      } else if (!initialized) {
        this.setState({ initialized: true });
      }
    }
  }

  render() {
    const { items: entityItemsState, descriptions, actions, entry_points, entry_point_id, component_attrs } = this.props;

    const list = entityItemsState.objects || [],
      { loading, meta } = entityItemsState;

    let component_name = entityItemsState.component;
    if (meta.data_mart && meta.data_mart.view_components) {
      const view_components = Object.keys(meta.data_mart.view_components);
      if (view_components.length && view_components.indexOf(component_name) < 0)
        component_name = view_components[0];
    }

    if (!component_name) {
      if (loading && list.length === 0) {
        const entry = (entry_points && entry_points[entry_point_id]) || {};
        const preferred = this.getCookiePreferences().view_component || entry.view_component || 'tile';
        const skeletonMode = preferred === 'list' || preferred === 'table' ? preferred : 'tile';
        return <EntitiesSkeleton mode={skeletonMode} />;
      }
      return <div/>;
    }

    const templates = this._resolveTemplates();
    const TemplateComponent = templates[component_name];
    if (!TemplateComponent) {
      if (loading && list.length === 0)
        return <EntitiesSkeleton mode="tile" />;
      return <div/>;
    }

    return React.createElement(TemplateComponent, {
      ref: this.setTemplateRef,
      items: list,
      actions,
      meta,
      loading,
      descriptions,
      data_mart: entry_points && entry_points[entry_point_id],
      component_attrs,
    });
  }
}


function mapState(state) {
  const treeChildren = state.terms && state.terms.tree && state.terms.tree.root && state.terms.tree.root.children;
  return {
    hasTermsTree: Boolean(treeChildren && treeChildren.length > 0),
    items: state.entities.items,
    descriptions: state.entities.descriptions,
  };
}


function mapDispatch(dispatch) {
  return {
    actions: bindActionCreators(Actions, dispatch),
    dispatch,
  };
}


export default connect(mapState, mapDispatch)(BaseEntities);
