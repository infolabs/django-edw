import React, { Component } from 'react';
import { renderListSkeletonItems } from 'components/EntitiesSkeleton';
import ListItemMixin from './ListItemMixin';


// Container

export default class List extends Component {
  setAreaRef = (area) => {
    this._area = area;
  };

  getAreaNode() {
    return this._area || null;
  }

  render() {
    const { items = [], actions, loading, descriptions, meta } = this.props;
    const isColdLoading = Boolean(loading && items.length === 0);
    const entities_class = loading
      ? (isColdLoading ? 'entities list-items ex-state-loading ex-state-skeleton' : 'entities list-items ex-state-loading')
      : 'entities list-items';

    return (
      <div
        className={entities_class}
        ref={this.setAreaRef}
        role={isColdLoading ? 'status' : undefined}
        aria-busy={loading ? 'true' : undefined}
      >
        {isColdLoading
          ? renderListSkeletonItems()
          : items.map((child, i) => (
              <ListItem
                key={child.id != null ? child.id : i}
                data={child}
                actions={actions}
                loading={loading}
                descriptions={descriptions}
                position={i}
                meta={meta}
              />
            ))}
      </div>
    );
  }
}

// Element

class ListItem extends ListItemMixin(Component) {
  render() {
    const { data, meta, descriptions } = this.props,
      url = data.extra && data.extra.url ? data.extra.url : data.entity_url,
      groupSize = data.extra && data.extra.group_size ? data.extra.group_size : 0;

    const groupDigit = groupSize ? (
      <div className="ex-pack">
        <span className="ex-digit">{groupSize}</span>
        <div><div><div/></div></div>
      </div>
    ) : null;

    let characteristics = data.short_characteristics || [],
      marks = data.short_marks || [];

    const descriptionsData = groupSize ? descriptions.groups : descriptions;
    if (descriptionsData && descriptionsData[data.id]) {
      characteristics = descriptionsData[data.id].characteristics || [];
      marks = descriptionsData[data.id].marks || [];
    }

    const className =
      'ex-catalog-item list-item' +
      (groupSize ? ' ex-catalog-item-variants' : '') +
      (descriptions.opened[data.id] ? ' ex-state-description' : '');

    const exAttrs = this.getExAttrs(data, characteristics, marks),
      exTags = this.getExTags(marks, data),
      descriptionBaloon = this.getDescriptionBaloon(data, characteristics, marks, descriptions, exAttrs, exTags) || null,
      title = groupSize && !meta.alike ? data.extra.group_name : data.entity_name,
      itemBlock = this.getItemBlock(url, data, title, descriptionBaloon, marks),
      itemContent = this.getItemContent(url, data, itemBlock, marks);

    return (
      <div
        className={className}
        ref={this.setAreaRef}
        onMouseEnter={this.handleMouseEnter}
        onMouseLeave={this.handleMouseLeave}
        style={{ minHeight: this.state.minHeight }}
      >
        {groupDigit}
        {itemContent}
      </div>
    );
  }
}
