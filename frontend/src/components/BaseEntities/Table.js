import React, { Component } from 'react';
import { renderTableSkeletonRows } from 'components/EntitiesSkeleton';
import TableItemMixin from 'components/BaseEntities/TableItemMixin';


// Container
export default class Table extends Component {
  setAreaRef = (area) => {
    this._area = area;
  };

  getAreaNode() {
    return this._area || null;
  }

  render_table_headers(table_titles = {}) {
    return (
      <thead>
        <tr>
          {Object.entries(table_titles).map(([key_name, field]) => (
            <th key={key_name}>{field}</th>
          ))}
        </tr>
      </thead>
    );
  }

  render() {
    const { items = [], actions, loading, descriptions, meta } = this.props;
    const rawTitles = (meta && meta.extra && meta.extra.table_titles) || {};
    const colCount = Math.max(1, Object.keys(rawTitles).length || 4);
    const table_titles = this.render_table_headers(rawTitles);
    const isColdLoading = Boolean(loading && items.length === 0);
    const wrapClass = loading
      ? (isColdLoading ? 'ex-base-table ex-state-loading ex-state-skeleton' : 'ex-base-table ex-state-loading')
      : 'ex-base-table';

    return (
      <div
        className={wrapClass}
        ref={this.setAreaRef}
        role={isColdLoading ? 'status' : undefined}
        aria-busy={loading ? 'true' : undefined}
      >
        <table className="table">
          {table_titles}
          <tbody>
            {isColdLoading
              ? renderTableSkeletonRows(colCount)
              : items.map((child, i) => (
                  <TableItem
                    key={child.id != null ? child.id : i}
                    data={child}
                    actions={actions}
                    loading={loading}
                    descriptions={descriptions}
                    position={i}
                    meta={meta}
                  />
                ))}
          </tbody>
        </table>
      </div>
    );
  }
}

class TableItem extends TableItemMixin(Component) {
  render() {
    const { data, meta, descriptions } = this.props;
    const rawTitles = (meta && meta.extra && meta.extra.table_titles) || {};

    let marks = data.short_marks || [];
    if (descriptions[data.id]) {
      marks = descriptions[data.id].marks || [];
    }

    const descriptionBaloon = this.getDescriptionBaloon(data, marks),
      itemContent = this.getItemContent(data, rawTitles, descriptionBaloon);

    return this.getItemBlock(itemContent);
  }
}
