import React from 'react';
import marked from 'utils/marked';
import { addTargetBlankForHtml } from '../../utils/htmlChanger';


const TileItemMixin = (Base) => class extends Base {
  constructor(props) {
    super(props);
    this.state = {
      h_pos: null,
    };
    this._mountTimer = null;
  }

  setAreaRef = (area) => {
    this._area = area;
  };

  getAreaNode() {
    return this._area || null;
  }

  componentWillUnmount() {
    if (this._mountTimer) {
      clearTimeout(this._mountTimer);
      this._mountTimer = null;
    }
  }

  handleMouseOver = (e) => {
    this.toggleDescription(e);
  };

  handleMouseOut = (e) => {
    this.toggleDescription(e);
  };

  handleMouseClick = (e) => {
    const { data, actions, meta } = this.props;
    if (data.extra && data.extra.group_size) {
      actions.notifyLoadingEntities();
      actions.expandGroup(data.id, meta);
      e.preventDefault();
      e.stopPropagation();
    }
  };

  toggleDescription(e) {
    const { data, actions, meta, descriptions } = this.props,
      id = data.id;

    if (this.getIsHover(e.clientX, e.clientY)) {
      actions.showDescription(id);

      if (data.extra && data.extra.group_size && !meta.alike && !descriptions.groups[id])
        actions.getEntityInfo(data, meta);

      if ((!data.extra || !data.extra.group_size) && !descriptions[id])
        actions.getEntityInfo(data);
    } else {
      actions.hideDescription(id);
    }
  }

  getIsHover(clientX, clientY) {
    const area = this.getAreaNode();
    if (!area || typeof area.getBoundingClientRect !== 'function')
      return false;

    const areaRect = area.getBoundingClientRect(),
      posX = clientX - areaRect.left,
      posY = clientY - areaRect.top;

    return posX >= 0 && posY >= 0 && posX <= areaRect.width && posY <= areaRect.height;
  }

  componentDidMount() {
    const area = this.getAreaNode(),
      info = area && area.getElementsByClassName && area.getElementsByClassName('ex-description-wrapper')[0];

    if (info && typeof window !== 'undefined') {
      this._mountTimer = setTimeout(() => {
        this._mountTimer = null;
        if (!this._area)
          return;
        const infoRect = info.getBoundingClientRect(),
          window_width = window.innerWidth,
          width = 250,
          left = infoRect.right,
          h_pos = window_width < left + width ? 'right' : 'left';
        this.setState({ h_pos });
      }, 10);
    }
  }

  getDescriptionBaloon(data, characteristics = []) {
    const annotations = {};
    if (data.extra && typeof data.extra === 'object') {
      for (const [key, val] of Object.entries(data.extra)) {
        if (val && typeof val === 'object' && 'name' in val && 'value' in val)
          annotations[key] = val;
      }
    }

    if (!characteristics.length)
      return null;

    const annotationKeys = Object.keys(annotations);

    return (
      <div className="ex-description-wrapper">
        <div className="ex-baloon">
          <div className="ex-arrow"/>
          <ul className="ex-attrs">
            {characteristics.map((child, i) => (
              <li
                className="characteristic"
                data-path={child.path}
                key={child.path || i}
                data-view-class={(child.view_class || []).join(' ')}
              >
                <strong>{child.name}:&nbsp;</strong>
                {(child.values || []).join('; ')}
              </li>
            ))}
            {annotationKeys.length !== 0 && (
              <li className="annotation">
                {annotationKeys.map((key) => (
                  <div key={key}>
                    <strong>{annotations[key].name}:&nbsp;</strong>
                    {Array.isArray(annotations[key].value)
                      ? annotations[key].value.map((val, k) => <span key={k}>{val};&nbsp;</span>)
                      : <span>{annotations[key].value}</span>}
                  </div>
                ))}
              </li>
            )}
          </ul>
        </div>
      </div>
    );
  }

  getItemContent(data, title, marks = []) {
    const url = data.extra?.url || data.entity_url;
    const chars = data.short_characteristics || [];
    const isRedirect = Boolean(chars.find((char) => char.path === 'entity/publication_wrapper/redirect-url'));
    const media = isRedirect ? addTargetBlankForHtml(data.media) : (data.media || '');
    return (
      <div className="ex-wrap-action">
        <div className="ex-media" dangerouslySetInnerHTML={{ __html: marked(media, { sanitize: false }) }}/>
        <ul className="ex-ribbons">
          {marks.map((child, i) => (
            <li
              className="ex-wrap-ribbon"
              key={child.path || i}
              data-name={child.name}
              data-path={child.path}
              data-view-class={(child.view_class || []).join(' ')}
            >
              <div className="ex-ribbon">{(child.values || []).join(', ')}</div>
            </li>
          ))}
        </ul>
        <div className="ex-wrap-title">
          <h4 className="ex-title">
            <a
              href={url}
              target={isRedirect ? '_blank' : '_self'}
              rel={isRedirect ? 'noopener noreferrer' : undefined}
              title={title}
            >
              {title}
              {data && data.similarity && data.similarity.score_pct != null && (
                <span className="ex-similarity-badge">{` ${Math.round(Number(data.similarity.score_pct))}%`}</span>
              )}
            </a>
          </h4>
        </div>
      </div>
    );
  }

  getItemBlock(descriptionBalloon, itemContent, groupDigit, groupSize) {
    if (!groupSize) {
      return (
        <div
          className="ex-catalog-item-block"
          onClickCapture={this.handleMouseClick}
        >
          {descriptionBalloon}
          {itemContent}
        </div>
      );
    }
    return (
      <div
        className="ex-catalog-item-block ex-catalog-item-variants"
        onClickCapture={this.handleMouseClick}
      >
        <div>
          <div>
            {descriptionBalloon}
            {groupDigit}
            {itemContent}
          </div>
        </div>
      </div>
    );
  }
};


export default TileItemMixin;
