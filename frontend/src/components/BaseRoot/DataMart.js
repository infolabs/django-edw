import React, {Component} from 'react';
import {connect} from 'react-redux';
import {bindActionCreators} from 'redux';
import Actions from '../../actions/index';
import Entities from 'components/Entities';
import Filters from 'components/Filters';
import Paginator from 'components/Paginator';
import ViewComponents from 'components/ViewComponents';
import Ordering from 'components/Ordering';
import Limits from 'components/Limits';
import Statistics from 'components/Statistics';
import Aggregation from 'components/Aggregation';
import ActiveFilterChips from 'components/ActiveFilterChips';
import DataMartsList from 'components/DataMartsList';
import GroupTitle from 'components/GroupTitle';
import NoDataTemplate from '../NoDataTemplate';
import {closest} from '../../utils/querySelector';


export function syncDataMartContainerAttributes(entry_point_id, count, prevCount, templateName) {
  if (typeof document === 'undefined' || !document.getElementsByClassName)
    return;
  if (count === prevCount && !(count === undefined && prevCount === undefined))
    return;

  const targetId = entry_point_id != null ? String(entry_point_id) : '';
  const elements = document.getElementsByClassName('ex-data-mart');
  for (let i = elements.length - 1; i >= 0; i--) {
    const element = elements[i],
      pki = element.attributes && element.attributes.getNamedItem('data-selected-entry-point-id'),
      pk = pki && pki.value;
    if (String(pk) === targetId) {
      const targets = [element];
      const container = closest(element, '.ex-data-mart-container');
      if (container) {
        container.classList.add(templateName);
        targets.push(container);
      }

      const is_initial = prevCount === undefined && count !== undefined;
      for (let j = targets.length - 1; j >= 0; j--) {
        const target = targets[j];
        target.setAttribute('template-name', templateName);
        target.setAttribute('data-data-count', count);
        if (is_initial)
          target.setAttribute('data-initial-data-count', count);
        else if (count === undefined && prevCount === undefined)
          target.setAttribute('data-initial-data-count', '0');
      }
    }
  }
}


export class DataMart extends Component {
  constructor(props) {
    super(props);
    this.state = {
      wasEmptyOnInit: props.count !== undefined ? props.count === 0 : null,
    };
  }

  _shouldHideSidebar() {
    if (this.props.hide_sidebar)
      return true;
    const {entry_points, entry_point_id, data_mart} = this.props;
    const ep = (entry_points && entry_points[entry_point_id]) || {};
    if (ep.show_tree === false || ep.show_tree === 'false' || ep.show_tree === 'False')
      return true;
    if (ep.template_name === 'data_mart_no_tree')
      return true;
    const vc = String((data_mart && data_mart.view_class) || '').trim();
    if (!vc)
      return false;
    const tokens = vc.split(/\s+/);
    return tokens.some((c) => c === 'hide-sidebar' || c === 'no-sidebar' || c === 'no-tree' || c === 'no-rubricator');
  }

  componentDidUpdate(prevProps) {
    const {count, entry_point_id} = this.props;
    const tplAttr = this._shouldHideSidebar() ? 'without-tree' : 'with-tree';
    syncDataMartContainerAttributes(entry_point_id, count, prevProps.count, tplAttr);

    if (count !== undefined && this.state.wasEmptyOnInit === null) {
      this.setState({wasEmptyOnInit: count === 0});
    }
  }

  render() {
    const {entry_point_id, entry_points, actions, component_attrs, loading, count} = this.props;
    const {wasEmptyOnInit} = this.state;
    const hideSidebar = this._shouldHideSidebar();
    const hasNoData = !loading && count === 0;
    const rawShowNoDataInBlock = entry_points[entry_point_id]?.show_no_data_in_block;
    const showNoDataInBlock =
      rawShowNoDataInBlock === true ||
      rawShowNoDataInBlock === 'True' ||
      rawShowNoDataInBlock === 'true' ||
      !wasEmptyOnInit;

    if (hasNoData && !showNoDataInBlock) {
      return <NoDataTemplate />;
    }

    return (
      <div className={`row ex-datamart${hideSidebar ? ' ex-datamart--no-sidebar' : ''}`}>
        {Object.keys(entry_points).length > 1 && (
          <div className="ex-datamart__col ex-datamart__datamarts">
            <DataMartsList
              entry_points={entry_points}
              entry_point_id={entry_point_id}
              actions={actions}
            />
          </div>
        )}
        {!hideSidebar && (
          <div className="ex-datamart__col ex-datamart__col--small sidebar-filter">
            <Filters entry_points={entry_points} entry_point_id={entry_point_id} component_attrs={component_attrs}/>
          </div>
        )}
        <div className={`ex-datamart__col ${hideSidebar ? 'ex-datamart__col--full' : 'ex-datamart__col--big'} main-col`}>
          <div className="main-col__top maincol-top">
            <div className="maincol-top__col ex-view-as">
              <ViewComponents entry_points={entry_points} entry_point_id={entry_point_id}/>
            </div>
            <Ordering entry_points={entry_points} entry_point_id={entry_point_id}/>
            <Limits entry_points={entry_points} entry_point_id={entry_point_id}/>
            <div className="maincol-top__col ex-statistic">
              <Statistics entry_points={entry_points} entry_point_id={entry_point_id}/>
            </div>
          </div>
          <div className="maincol-top maincol-top--group">
            <div className="ex-datamart__col ex-group-title">
              <GroupTitle/>
            </div>
          </div>
          {!hideSidebar && <ActiveFilterChips />}
          {hasNoData && showNoDataInBlock && <NoDataTemplate />}
          {!hasNoData && (
            <Entities
              entry_points={entry_points}
              entry_point_id={entry_point_id}
              component_attrs={component_attrs}
            />
          )}
          <Paginator entry_points={entry_points} entry_point_id={entry_point_id}/>
          <Aggregation entry_points={entry_points} entry_point_id={entry_point_id}/>
        </div>
      </div>
    );
  }
}


function mapState(state) {
  const items = state.entities && state.entities.items;
  return {
    loading: Boolean(items && items.loading),
    count: items && items.meta ? items.meta.count : undefined,
    data_mart: items && items.meta ? items.meta.data_mart : undefined,
  };
}

function mapDispatch(dispatch) {
  return {
    actions: bindActionCreators(Actions, dispatch),
    dispatch,
  };
}


export default connect(mapState, mapDispatch)(DataMart);
