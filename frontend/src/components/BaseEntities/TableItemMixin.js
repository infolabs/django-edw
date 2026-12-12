import React from 'react';
import marked from 'utils/marked';

const TableItemMixin = (Base) => class extends Base {
  constructor(props) {
    super(props);
    this.state = {
      isHover: false,
      v_pos: null,
    };
    this._hoverTimer = null;
    this._measureTimer = null;
  }

  setAreaRef = (area) => {
    this._area = area;
  };

  getAreaNode() {
    return this._area || null;
  }

  componentWillUnmount() {
    if (this._hoverTimer) {
      clearTimeout(this._hoverTimer);
      this._hoverTimer = null;
    }
    if (this._measureTimer) {
      clearTimeout(this._measureTimer);
      this._measureTimer = null;
    }
  }

  measureBalloonPosition() {
    const area = this.getAreaNode(),
      info = area && area.getElementsByClassName && area.getElementsByClassName('ex-catalog-item-block')[0];

    if (!info || typeof window === 'undefined')
      return;

    const baloon = area.getElementsByClassName('ex-baloon')[0];
    if (!baloon)
      return;

    const infoRect = info.getBoundingClientRect(),
      window_height = window.innerHeight;

    if (this._measureTimer)
      clearTimeout(this._measureTimer);

    this._measureTimer = setTimeout(() => {
      this._measureTimer = null;
      if (!this._area || !baloon)
        return;
      baloon.style.display = 'block';
      const baloonInfo = baloon.getBoundingClientRect();
      const v_pos = window_height < infoRect.bottom + baloonInfo.height ? 'bottom' : 'top';
      baloon.removeAttribute('style');
      if (this.state.v_pos !== v_pos)
        this.setState({ v_pos });
    }, 10);
  }

  componentDidMount() {
    this.measureBalloonPosition();
  }

  handleMouseOver = () => {
    this.measureBalloonPosition();
    if (this._hoverTimer)
      clearTimeout(this._hoverTimer);
    this._hoverTimer = setTimeout(() => {
      this._hoverTimer = null;
      this.setState({ isHover: true }, () => this.toggleDescription(true));
    }, 10);
  };

  handleMouseOut = () => {
    if (this._hoverTimer)
      clearTimeout(this._hoverTimer);
    this._hoverTimer = setTimeout(() => {
      this._hoverTimer = null;
      this.setState({ isHover: false }, () => this.toggleDescription(false));
    }, 10);
  };

  toggleDescription(isHover = this.state.isHover) {
    const { data, actions, descriptions } = this.props,
      id = data.id;
    if (isHover) {
      actions.showDescription(id);
      if (!descriptions[id])
        actions.getEntityInfo(data);
    } else {
      actions.hideDescription(id);
    }
  }

  getDescriptionBaloon(_data, marks = []) {
    if (!marks.length)
      return null;

    return (
      <div className="ex-description-wrapper">
        <div className="ex-baloon">
          {this.state.v_pos === 'top' && (
            <div className="ex-baloon-arrow">
              <div className="ex-arrow"/>
            </div>
          )}
          <ul className="ex-baloon-ribbons">
            {marks.map((child, i) => (
              <li
                className="ex-baloon-ribbon"
                key={child.path || i}
                data-name={child.name}
                data-path={child.path}
                data-view-class={(child.view_class || []).join(' ')}
              >
                <div className="ex-baloon-ribbon">{(child.values || []).join(', ')}</div>
              </li>
            ))}
          </ul>
          {this.state.v_pos === 'bottom' && (
            <div className="ex-baloon-arrow">
              <div className="ex-arrow"/>
            </div>
          )}
        </div>
      </div>
    );
  }

  renderTitle(data, cellKey = 'entity_name') {
    const title = data.entity_name;
    const url = data.extra?.url || data.entity_url;

    return (
      <td key={cellKey} className="table-element">
        <a href={url} title={title}>
          {title}
        </a>
      </td>
    );
  }

  renderMedia(data, cellKey = 'media') {
    return (
      <td
        key={cellKey}
        className="table-image table-element"
        dangerouslySetInnerHTML={{ __html: marked(data.media || '', { sanitize: false }) }}
      />
    );
  }

  renderEllipsis(descriptionBalloon, cellKey = 'short_marks') {
    return descriptionBalloon ? (
      <td key={cellKey} className="table-element">
        <div className={`ex-catalog-item ${this.state.isHover ? 'ex-state-description' : ''}`}>
          <i
            className="fa fa-ellipsis-h fa-lg more-info ex-catalog-item-block"
            aria-hidden="true"
            onMouseOver={this.handleMouseOver}
            onMouseOut={this.handleMouseOut}
          >
            {descriptionBalloon}
          </i>
        </div>
      </td>
    ) : (
      <td key={cellKey} className="table-element">
        <i className="fa fa-ellipsis-h fa-lg more-info disabled" aria-hidden="true"/>
      </td>
    );
  }

  renderDefault(cellKey = 'default') {
    return <td key={cellKey} className="table-element">&nbsp;</td>;
  }

  getRenderFields() {
    return {
      entity_name: (data, key) => this.renderTitle(data, key),
      media: (data, key) => this.renderMedia(data, key),
      default: (_data, key) => this.renderDefault(key),
      short_marks: (balloon, key) => this.renderEllipsis(balloon, key),
    };
  }

  getItemContent(data, tableFields = {}, descriptionBaloon = null) {
    const content = [];
    const fieldRenders = this.getRenderFields();
    const fieldKeys = Object.keys(tableFields);
    const hasMarksColumn = fieldKeys.includes('short_marks') && 'short_marks' in fieldRenders;

    for (const key of fieldKeys) {
      if (key === 'short_marks' && hasMarksColumn)
        continue;
      if (key in fieldRenders)
        content.push(fieldRenders[key](data, key));
      else
        content.push(this.renderDefault(key));
    }

    if (hasMarksColumn)
      content.push(this.renderEllipsis(descriptionBaloon, 'short_marks'));

    return content;
  }

  getItemBlock(itemContent) {
    return (
      <tr
        className="table-item table-row ex-catalog-item"
        ref={this.setAreaRef}
        data-vertical-position={this.state.v_pos}
      >
        {itemContent}
      </tr>
    );
  }
};

export default TableItemMixin;
