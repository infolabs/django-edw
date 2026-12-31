import React from 'react';
import marked from 'utils/marked';
import { addTargetBlankForHtml } from '../../utils/htmlChanger';
import {
  extractPubRubrics,
  filterNonDuplicateListTags,
  filterVisibleCharacteristics,
  formatPubDate,
  getVisibleRibbonMarks,
} from './entityCardMeta';


function formatListAttrUrl(rawValue) {
  const s = String(rawValue || '').trim();
  if (!/^https?:\/\//i.test(s))
    return null;
  try {
    const u = new URL(s);
    const host = (u.hostname || s).replace(/^www\./i, '');
    const tail = u.pathname && u.pathname !== '/' ? u.pathname.replace(/\/$/, '') : '';
    return { href: s, label: tail && tail.length <= 18 ? `${host}${tail}` : host };
  } catch (_e) {
    return { href: s, label: s.replace(/^https?:\/\/(www\.)?/i, '').replace(/\/$/, '') };
  }
}


const TOGGLE_DESCRIPTION_DELAY = 100;

const ListItemMixin = (Base) => class extends Base {
  constructor(props) {
    super(props);
    this.state = {
      minHeight: 0,
      isHover: false,
    };
    this._hoverTimer = null;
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
  }

  handleMouseEnter = () => {
    this.setHoverState(true);
  };

  handleMouseLeave = () => {
    this.setHoverState(false);
  };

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

  componentDidUpdate(prevProps) {
    if (this.props.loading !== prevProps.loading)
      this.setState({ minHeight: 'auto' });
  }

  setHoverState(nextIsHover) {
    const { data, meta, actions, descriptions } = this.props;
    if (data && data.entity_model === 'person')
      return;
    const id = data.id;

    if (this.state.isHover === nextIsHover && !this._hoverTimer)
      return;

    this.setState({ isHover: nextIsHover });

    if (this._hoverTimer)
      clearTimeout(this._hoverTimer);

    this._hoverTimer = setTimeout(() => {
      this._hoverTimer = null;
      if (this.state.isHover !== nextIsHover)
        return;

      if (nextIsHover) {
        const area = this.getAreaNode();
        if (area && typeof area.getBoundingClientRect === 'function') {
          const areaRect = area.getBoundingClientRect();
          this.setState({ minHeight: areaRect.height });
        }

        actions.showDescription(id);

        if (data.extra && data.extra.group_size && !meta.alike && !descriptions.groups[id])
          actions.getEntityInfo(data, meta);

        if ((!data.extra || !data.extra.group_size) && !descriptions[id])
          actions.getEntityInfo(data);
      } else {
        this.setState({ minHeight: 'auto' });
        actions.hideDescription(id);
      }
    }, TOGGLE_DESCRIPTION_DELAY);
  }

  toggleDescription(e) {
    const lastIsHover = this.getIsHover(e.clientX, e.clientY);
    this.setHoverState(lastIsHover);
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

  getExAttrs(data, characteristics = [], marks = null) {
    const annotations = {};
    if (data && data.extra && typeof data.extra === 'object') {
      for (const [key, val] of Object.entries(data.extra)) {
        if (val && typeof val === 'object' && 'name' in val && 'value' in val && val.value != null)
          annotations[key] = val;
      }
    }

    const resolvedMarks = Array.isArray(marks)
      ? marks
      : (data && Array.isArray(data.short_marks) ? data.short_marks : []);
    const visibleCharacteristics = filterVisibleCharacteristics(data, characteristics, resolvedMarks, 'list');
    const annotationKeys = Object.keys(annotations);

    if (!visibleCharacteristics.length && !annotationKeys.length)
      return null;

    return (
      <ul className="ex-attrs">
        {annotationKeys.length !== 0 && (
          <li className="annotation">
            {annotationKeys.map((key) => (
              annotations[key].value != null ? (
                <div key={key}>
                  <strong>{annotations[key].name}:&nbsp;</strong>
                  {Array.isArray(annotations[key].value)
                    ? annotations[key].value.map((val, k) => <span key={k}>{val};&nbsp;</span>)
                    : <span>{annotations[key].value}</span>}
                </div>
              ) : null
            ))}
          </li>
        )}
        {visibleCharacteristics.map((child, i) => {
          const vals = Array.isArray(child.values) ? child.values : [];
          const urlInfo = vals.length === 1 ? formatListAttrUrl(vals[0]) : null;
          return (
            <li
              className={`ex-attr-chip${urlInfo ? ' is-url-chip' : ''}`}
              data-path={child.path}
              key={child.path || i}
              data-view-class={(child.view_class || []).join(' ')}
            >
              {!urlInfo && <strong className="ex-attr-key">{child.name}:&nbsp;</strong>}
              {urlInfo ? (
                <a
                  href={urlInfo.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="ex-attr-link"
                  title={urlInfo.href}
                  onClick={(e) => e.stopPropagation()}
                >
                  <span>{urlInfo.label}</span>
                  <span className="ex-attr-ext" aria-hidden="true">&nbsp;↗</span>
                </a>
              ) : (
                <span className="ex-attr-val">{vals.join('; ')}</span>
              )}
            </li>
          );
        })}
      </ul>
    );
  }

  getExTags(marks = [], data = null) {
    const visibleMarks = filterNonDuplicateListTags(data, marks);
    if (!visibleMarks.length)
      return null;
    return (
      <ul className="ex-tags">
        {visibleMarks.map((child, i) => (
          <li
            className="ex-tag"
            key={child.path || i}
            data-name={child.name}
            data-path={child.path}
            data-view-class={(child.view_class || []).join(' ')}
          >
            <i className="fa fa-tag"/>&nbsp;
            {(child.values || []).join(', ')}
          </li>
        ))}
      </ul>
    );
  }

  getDescriptionBaloon(data, _characteristics, _marks, descriptions, exAttrs, exTags) {
    const showTags = Boolean(descriptions && descriptions.opened && data && descriptions.opened[data.id] && exTags);
    if (exAttrs || showTags) {
      return (
        <div className="ex-description-wrapper">
          {exAttrs}
          {showTags ? exTags : null}
        </div>
      );
    }
    return null;
  }

  _isRedirectEntity(data) {
    const chars = (data && data.short_characteristics) || [];
    return Boolean(chars.find((char) => char.path === 'entity/publication_wrapper/redirect-url'));
  }

  getItemBlock(url, data, title, descriptionBaloon, marks = null) {
    const isRedirect = this._isRedirectEntity(data);
    const isPerson = data && data.entity_model === 'person';
    const position = data && data.extra && data.extra.position ? String(data.extra.position).trim() : '';
    const expDisplay = isPerson && data && data.extra && data.extra.experience_years_display
      ? String(data.extra.experience_years_display).trim()
      : (isPerson && data && data.extra && data.extra.experience_years
        ? String(data.extra.experience_years).trim()
        : '');
    const stageBadge = isPerson && data && data.extra && data.extra.stage_badge_label
      ? String(data.extra.stage_badge_label).trim()
      : (expDisplay ? `${expDisplay} в ИТ` : '');
    const shortBio = isPerson && data.extra && data.extra.short_bio
      ? String(data.extra.short_bio).trim()
      : '';
    const competencies = isPerson && data && data.extra && Array.isArray(data.extra.competencies)
      ? data.extra.competencies.filter(Boolean)
      : [];
    const pubDate = !isPerson && data && data.extra
      ? formatPubDate(data.extra)
      : '';
    const pubSubtitle = !isPerson && data && data.extra && data.extra.short_subtitle
      ? String(data.extra.short_subtitle).trim()
      : '';
    const resolvedMarks = Array.isArray(marks)
      ? marks
      : (data && Array.isArray(data.short_marks) ? data.short_marks : []);
    const { primaryRubrics: pubRubrics } = !isPerson
      ? extractPubRubrics(data, resolvedMarks)
      : { primaryRubrics: [] };
    const simPct = data && data.similarity && data.similarity.score_pct != null
      ? Math.round(Number(data.similarity.score_pct))
      : null;
    return (
      <div className={`wrap-list-item__description${isPerson ? ' wrap-list-item__description--person' : ''}`}>
        {!isPerson && (pubDate || pubRubrics.length > 0) && (
          <div className="ex-pub-meta ex-pub-list-meta">
            {pubRubrics.map((rubric, rIdx) => (
              <span className="ex-pub-rubric ex-pub-list-rubric" key={rIdx}>{rubric}</span>
            ))}
            {pubDate && <time className="ex-pub-date ex-pub-list-date">{pubDate}</time>}
          </div>
        )}
        <a
          href={url}
          target={isRedirect ? '_blank' : '_self'}
          rel={isRedirect ? 'noopener noreferrer' : undefined}
        >
          <h4>
            {title}
            {simPct != null && (
              <span className="ex-similarity-badge">{` ${simPct}%`}</span>
            )}
          </h4>
        </a>
        {!isPerson && pubSubtitle && (
          <p className="ex-pub-list-lead">{pubSubtitle}</p>
        )}
        {(position || stageBadge) && (
          <div className="ex-person-meta-row">
            {position && <span className="ex-person-position">{position}</span>}
            {stageBadge && <span className="ex-person-exp-inline">{stageBadge}</span>}
          </div>
        )}
        {shortBio && <p className="ex-person-bio">{shortBio}</p>}
        {isPerson && competencies.length > 0 ? (
          <ul className="ex-person-tags ex-person-tags--list" aria-label="Компетенции">
            {competencies.map((tag, idx) => (
              <li className="ex-person-tag" key={idx}>{tag}</li>
            ))}
          </ul>
        ) : descriptionBaloon}
        {isPerson && url && (
          <div className="ex-person-cta ex-person-cta--list">
            <a href={url}>Профиль и CV <span className="ex-person-cta__arrow" aria-hidden="true">→</span></a>
          </div>
        )}
      </div>
    );
  }

  getItemContent(_url, data, itemBlock, marks = [], wrapperClassName = 'wrap-list-item') {
    const isRedirect = this._isRedirectEntity(data);
    const isPerson = data && data.entity_model === 'person';
    const media = isRedirect ? addTargetBlankForHtml(data.media) : (data.media || '');
    const hasMedia = Boolean(String(media || '').trim());
    const visibleRibbons = !isPerson ? getVisibleRibbonMarks(marks) : [];
    const itemWrapperClass = isPerson ? `${wrapperClassName} wrap-list-item--person` : wrapperClassName;
    return (
      <div
        className={itemWrapperClass}
        onClickCapture={this.handleMouseClick}
      >
        <div className="row wrap-list-item__content">
          <div className="wrap-list-item__image">
            <div className="ex-media" dangerouslySetInnerHTML={{ __html: marked(media, { sanitize: false }) }}/>
            {!isPerson && hasMedia && visibleRibbons.length > 0 && (
              <ul className="ex-ribbons">
                {visibleRibbons.map((child, i) => (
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
            )}
          </div>
          {itemBlock}
        </div>
      </div>
    );
  }
};


export default ListItemMixin;
