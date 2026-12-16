import React, { Component } from 'react';
import { renderTileSkeletonItems } from 'components/EntitiesSkeleton';
import TileItemMixin from './TileItemMixin';


// Container

export default class Tile extends Component {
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
      ? (isColdLoading ? 'entities ex-tiles ex-state-loading ex-state-skeleton' : 'entities ex-tiles ex-state-loading')
      : 'entities ex-tiles';

    return (
      <ul
        className={entities_class}
        ref={this.setAreaRef}
        role={isColdLoading ? 'status' : undefined}
        aria-busy={loading ? 'true' : undefined}
      >
        {isColdLoading
          ? renderTileSkeletonItems()
          : items.map((child, i) => (
              <TileItem
                key={child.id != null ? child.id : i}
                data={child}
                actions={actions}
                descriptions={descriptions}
                position={i}
                meta={meta}
              />
            ))}
      </ul>
    );
  }
}

// Element

class TileItem extends TileItemMixin(Component) {
  render() {
    const { data, position, meta, descriptions } = this.props,
      index = position + (meta.offset || 0),
      groupSize = data.extra && data.extra.group_size ? data.extra.group_size : 0;

    const groupDigit = groupSize ? <span className="ex-digit">{groupSize}</span> : null;

    let liClass = 'ex-catalog-item';
    if (descriptions.opened[data.id])
      liClass += ' ex-state-description';

    let characteristics = data.short_characteristics || [],
      marks = data.short_marks || [];

    const descriptions_data = groupSize ? descriptions.groups : descriptions;
    if (descriptions_data && descriptions_data[data.id]) {
      characteristics = descriptions_data[data.id].characteristics || [];
      marks = descriptions_data[data.id].marks || [];
    }

    const descriptionBaloon = this.getDescriptionBaloon(data, characteristics),
      title = groupSize && !meta.alike ? data.extra.group_name : data.entity_name,
      itemContent = this.getItemContent(data, title, marks, groupSize ? null : descriptionBaloon),
      itemBlock = this.getItemBlock(descriptionBaloon, itemContent, groupDigit, groupSize);

    return (
      <li
        className={liClass}
        ref={this.setAreaRef}
        data-horizontal-position={this.state.h_pos}
        data-vertical-position="center"
        data-index={index}
        onMouseEnter={this.handleMouseEnter}
        onMouseLeave={this.handleMouseLeave}
      >
        {itemBlock}
      </li>
    );
  }
}
