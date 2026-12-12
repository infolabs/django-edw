import { connect } from 'react-redux';
import { bindActionCreators } from 'redux';
import React, { Component } from 'react';
import Actions from '../../actions/index';
import Paginator from 'components/Paginator';
import Entities from 'components/Entities';
import DataMartsList from 'components/DataMartsList';
import Statistics from 'components/Statistics';
import { syncDataMartContainerAttributes } from './DataMart';


class Related extends Component {
  componentDidUpdate(prevProps) {
    const { count, entry_point_id } = this.props;
    syncDataMartContainerAttributes(entry_point_id, count, prevProps.count, 'related');
  }

  render() {
    const { entry_points, entry_point_id, actions, component_attrs } = this.props;

    const entry_point = entry_points[entry_point_id] || {},
      mart_url = entry_point.url || '',
      mart_name = entry_point.name || '';

    const multi = Object.keys(entry_points).length > 1;

    const title = (
      <div className="ex-title">
        {mart_url !== '' ? (
          <h3><a href={mart_url} title={mart_name}>{mart_name}</a></h3>
        ) : (
          <h3>{mart_name}</h3>
        )}
      </div>
    );

    return (
      <div className="ex-related-datamart">
        <div className="row">
          {multi ? (
            <div className="ex-title">
              <DataMartsList
                entry_points={entry_points}
                entry_point_id={entry_point_id}
                actions={actions}
              />
            </div>
          ) : title}
          <div className="ex-statistic">
            <Statistics entry_points={entry_points} entry_point_id={entry_point_id} />
          </div>
          <div className="ex-paginator">
            <Paginator
              entry_points={entry_points}
              entry_point_id={entry_point_id}
              hide_page_numbers={true}
            />
          </div>
        </div>
        <div className="ex-entities">
          <Entities
            entry_points={entry_points}
            entry_point_id={entry_point_id}
            component_attrs={component_attrs}
          />
        </div>
      </div>
    );
  }
}

function mapState(state) {
  const items = state.entities && state.entities.items;
  return {
    count: items && items.meta ? items.meta.count : undefined,
  };
}

function mapDispatch(dispatch) {
  return {
    actions: bindActionCreators(Actions, dispatch),
    dispatch,
  };
}


export default connect(mapState, mapDispatch)(Related);
