import React, { Component } from 'react';
import { Provider, connect } from 'react-redux';
import { bindActionCreators } from 'redux';
import Actions from '../actions/index';
import DataMart from 'components/BaseRoot/DataMart';
import Related from 'components/BaseRoot/Related';


function safeJsonParse(raw, fallback) {
  if (!raw || typeof raw !== 'string')
    return fallback;
  try {
    return JSON.parse(raw);
  } catch (_err) {
    return fallback;
  }
}


class BaseRootInner extends Component {
  constructor(props) {
    super(props);
    const getTemplates = props.getTemplates || BaseRoot.getTemplates;
    this.templates = getTemplates();
    this._cachedEntryPointsRaw = undefined;
    this._cachedEntryPoints = {};
    this._cachedComponentAttrsRaw = undefined;
    this._cachedComponentAttrs = {};
  }

  _resolveDomConfig(dom_attrs) {
    const entryPointsItem = dom_attrs && dom_attrs.getNamedItem('data-entry-points');
    const entryPointsRaw = entryPointsItem ? entryPointsItem.value : '';
    if (entryPointsRaw !== this._cachedEntryPointsRaw) {
      this._cachedEntryPointsRaw = entryPointsRaw;
      this._cachedEntryPoints = safeJsonParse(entryPointsRaw, {});
    }

    const compAttrsItem = dom_attrs && dom_attrs.getNamedItem('data-component-attrs');
    const compAttrsRaw = compAttrsItem ? compAttrsItem.value : '';
    if (compAttrsRaw !== this._cachedComponentAttrsRaw) {
      this._cachedComponentAttrsRaw = compAttrsRaw;
      this._cachedComponentAttrs = compAttrsRaw ? safeJsonParse(compAttrsRaw, {}) : {};
    }

    const entryPointIdAttr = dom_attrs && dom_attrs.getNamedItem('data-selected-entry-point-id');
    let entry_points = this._cachedEntryPoints;
    if (Object.keys(entry_points).length === 0 && entryPointIdAttr) {
      entry_points = {[entryPointIdAttr.value]: {}};
    }

    return {
      entry_points,
      component_attrs: this._cachedComponentAttrs,
      selectedAttrValue: entryPointIdAttr ? entryPointIdAttr.value : null,
    };
  }

  render() {
    const { dom_attrs, actions, active_mart_id } = this.props;
    const { entry_points, component_attrs, selectedAttrValue } = this._resolveDomConfig(dom_attrs);

    let entry_point_id;
    if (active_mart_id != null && active_mart_id !== '') {
      entry_point_id = active_mart_id;
    } else if (selectedAttrValue != null) {
      entry_point_id = selectedAttrValue;
    } else {
      for (const key of Object.keys(entry_points)) {
        const parsed = parseInt(key, 10);
        if (!Number.isNaN(parsed)) {
          entry_point_id = key;
          break;
        }
      }
    }

    const activeEntryPoint = (entry_point_id != null && entry_points[entry_point_id]) || {};
    const template_name = activeEntryPoint.template_name || 'data_mart';
    const TemplateComponent = this.templates[template_name] || DataMart;

    return React.createElement(TemplateComponent, {
      entry_points,
      entry_point_id,
      actions,
      component_attrs,
    });
  }
}


function mapState(state) {
  return {
    active_mart_id: state.datamart_list && state.datamart_list.active_mart_id,
  };
}

function mapDispatch(dispatch) {
  return {
    actions: bindActionCreators(Actions, dispatch),
    dispatch,
  };
}

const ConnectedBaseRootInner = connect(mapState, mapDispatch)(BaseRootInner);


const DataMartNoTree = (props) => <DataMart {...props} hide_sidebar={true} />;


export default class BaseRoot extends Component {
  static getTemplates() {
    return {
      data_mart: DataMart,
      data_mart_no_tree: DataMartNoTree,
      related: Related,
    };
  }

  render() {
    const { store, getTemplates, ...rest } = this.props;
    const resolvedGetTemplates = getTemplates || this.constructor.getTemplates || BaseRoot.getTemplates;
    const content = (
      <ConnectedBaseRootInner
        {...rest}
        getTemplates={resolvedGetTemplates}
      />
    );
    return store ? <Provider store={store}>{content}</Provider> : content;
  }
}
