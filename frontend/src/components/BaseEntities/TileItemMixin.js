import React from 'react';
function formatAttrDisplayUrl(rawValue) {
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

function formatTilePubDate(extra) {
  if (!extra || typeof extra !== 'object')
    return '';
  if (extra.published_date_display)
    return String(extra.published_date_display).trim();
  if (!extra.published_at)
    return '';
  try {
    const dt = new Date(extra.published_at);
    if (Number.isNaN(dt.getTime()))
      return '';
    return dt.toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' }).replace(/\s*г\.$/, '');
  } catch (_e) {
    return '';
  }
}

function renderAttrValue(child) {
  const vals = Array.isArray(child.values) ? child.values : [];
  if (vals.length === 1) {
    const parsed = formatAttrDisplayUrl(vals[0]);
    if (parsed) {
      return (
        <a
          href={parsed.href}
          target="_blank"
          rel="noopener noreferrer"
          className="ex-attr-link"
          title={parsed.href}
          onClick={(e) => e.stopPropagation()}
        >
          <span>{parsed.label}</span>
          <span className="ex-attr-ext" aria-hidden="true">&nbsp;↗</span>
        </a>
      );
    }
  }
  return <span className="ex-attr-val">{vals.join('; ')}</span>;
}

function extractPersonStageMeta(data, marks = []) {
  const items = [];
  const seen = new Set();
  const labelNames = [];
  const pushItem = (raw, kind) => {
    const text = String(raw || '').trim();
    if (!text || seen.has(text))
      return;
    seen.add(text);
    items.push({ text, kind });
  };
  const pushLabel = (raw) => {
    const name = String(raw || '').trim();
    if (name && labelNames.indexOf(name) === -1)
      labelNames.push(name);
  };

  if (Array.isArray(marks)) {
    for (let i = 0; i < marks.length; i++) {
      const mk = marks[i];
      const vcls = (mk && Array.isArray(mk.view_class)) ? mk.view_class : [];
      const path = String((mk && mk.path) || '');
      const isHiddenMark = (
        vcls.indexOf('hidden') !== -1 ||
        vcls.indexOf('hide-in-ribbon') !== -1 ||
        vcls.indexOf('hide-in-tags') !== -1 ||
        path.indexOf('entity/') === 0
      );
      if (mk && Array.isArray(mk.values) && !isHiddenMark && mk.values.length) {
        if (mk.name)
          pushLabel(mk.name);
        mk.values.forEach((v) => pushItem(v, 'mark'));
      }
    }
  }
  if (data && data.extra && Array.isArray(data.extra.competencies)) {
    data.extra.competencies.forEach((v) => pushItem(v, 'characteristic'));
  }
  const chars = (data && data.short_characteristics) || [];
  for (let i = 0; i < chars.length; i++) {
    const ch = chars[i];
    if (ch && Array.isArray(ch.values) && ch.values.length) {
      if (ch.name)
        pushLabel(ch.name);
      ch.values.forEach((v) => pushItem(v, 'characteristic'));
    }
  }

  let label = 'Компетенции';
  if (labelNames.length === 1) {
    label = labelNames[0];
  } else if (labelNames.length > 1) {
    label = labelNames.slice(0, 2).join(' · ');
  }
  return { label, items };
}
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

  handleMouseEnter = () => {
    const { data, actions, meta, descriptions } = this.props;
    if (data && data.entity_model === 'person')
      return;
    const id = data.id;
    if (!descriptions.opened[id])
      actions.showDescription(id);

    if (data.extra && data.extra.group_size && !meta.alike && !descriptions.groups[id])
      actions.getEntityInfo(data, meta);

    if ((!data.extra || !data.extra.group_size) && !descriptions[id])
      actions.getEntityInfo(data);
  };

  handleMouseLeave = () => {
    const { data, actions, descriptions } = this.props;
    if (data && data.entity_model === 'person')
      return;
    const id = data.id;
    if (descriptions.opened[id])
      actions.hideDescription(id);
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

  toggleDescription(e) {
    const { data, actions, meta, descriptions } = this.props,
      id = data.id;
    if (data && data.entity_model === 'person')
      return;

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
            {characteristics.map((child, i) => {
              const isUrlOnly = Array.isArray(child.values) && child.values.length === 1 && Boolean(formatAttrDisplayUrl(child.values[0]));
              return (
                <li
                  className={`characteristic ex-attr-chip${isUrlOnly ? ' is-url-chip' : ''}`}
                  data-path={child.path}
                  key={child.path || i}
                  data-view-class={(child.view_class || []).join(' ')}
                >
                  {!isUrlOnly && <strong className="ex-attr-key">{child.name}:&nbsp;</strong>}
                  {renderAttrValue(child)}
                </li>
              );
            })}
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

  getItemContent(data, title, marks = [], descriptionBalloon = null) {
    const url = data.extra?.url || data.entity_url;
    const chars = data.short_characteristics || [];
    const isRedirect = Boolean(chars.find((char) => char.path === 'entity/publication_wrapper/redirect-url'));
    const media = isRedirect ? addTargetBlankForHtml(data.media) : (data.media || '');
    const isPerson = data.entity_model === 'person';
    const position = data.extra && data.extra.position ? String(data.extra.position).trim() : '';
    const shortBio = isPerson && data.extra && data.extra.short_bio
      ? String(data.extra.short_bio).trim()
      : '';
    const stageMeta = isPerson ? extractPersonStageMeta(data, marks) : { label: '', items: [] };
    const visibleTags = stageMeta.items.slice(0, 3);
    const hiddenTags = stageMeta.items.slice(3);
    const hasStageTags = isPerson && visibleTags.length > 0;
    const pubDate = !isPerson && data && data.extra ? formatTilePubDate(data.extra) : '';
    const pubSubtitle = !isPerson && data && data.extra && data.extra.short_subtitle
      ? String(data.extra.short_subtitle).trim()
      : '';
    const pubRubrics = !isPerson && data && data.extra && Array.isArray(data.extra.rubrics)
      ? data.extra.rubrics.filter(Boolean).slice(0, 2)
      : [];
    const hasPubMeta = !isPerson && Boolean(pubDate || pubRubrics.length > 0 || pubSubtitle);
    return (
      <div className={`ex-wrap-action${isPerson ? ' ex-wrap-action--person' : ''}`}>
        <div className={`ex-media-stage${hasStageTags ? ' has-person-tags' : ''}`}>
          <div className="ex-media" dangerouslySetInnerHTML={{ __html: marked(media, { sanitize: false }) }}/>
          {hasStageTags && (
            <a
              href={url}
              tabIndex={-1}
              className="ex-person-stage-tags"
              aria-label={`${stageMeta.label}: ${stageMeta.items.map((it) => it.text).join(', ')}`}
            >
              <span className="ex-person-stage-tags__label">{stageMeta.label}</span>
              <ul className="ex-person-stage-tags__list">
                {visibleTags.map((item, idx) => (
                  <li
                    className={`ex-person-stage-tag${item.kind === 'mark' ? ' ex-person-stage-tag--mark' : ''}`}
                    key={idx}
                  >
                    {item.text}
                  </li>
                ))}
                {hiddenTags.length > 0 && (
                  <li
                    className="ex-person-stage-tag ex-person-stage-tag--more"
                    title={hiddenTags.map((it) => it.text).join(', ')}
                  >
                    {`+${hiddenTags.length}`}
                  </li>
                )}
              </ul>
            </a>
          )}
          {!isPerson && descriptionBalloon}
        </div>
        {!isPerson && (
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
        )}
        <div className={`ex-wrap-title${hasPubMeta ? ' ex-wrap-title--rich' : ''}`}>
          {!isPerson ? (
            <div className="ex-pub-tile-body">
              {(pubDate || pubRubrics.length > 0) && (
                <div className="ex-pub-tile-meta">
                  {pubRubrics.slice(0, 1).map((rubric, rIdx) => (
                    <span className="ex-pub-tile-rubric" key={rIdx}>{rubric}</span>
                  ))}
                  {pubDate && <time className="ex-pub-tile-date">{pubDate}</time>}
                </div>
              )}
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
              {pubSubtitle && (
                <p className="ex-pub-tile-lead">{pubSubtitle}</p>
              )}
            </div>
          ) : (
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
          )}
          {position && <div className="ex-person-position">{position}</div>}
          {shortBio && <p className="ex-person-bio">{shortBio}</p>}
          {hasStageTags && (
            <ul className="ex-person-tags ex-person-tags--touch">
              {visibleTags.map((item, idx) => (
                <li
                  className={`ex-person-tag${item.kind === 'mark' ? ' ex-person-tag--mark' : ''}`}
                  key={idx}
                >
                  {item.text}
                </li>
              ))}
              {hiddenTags.length > 0 && (
                <li
                  className="ex-person-tag ex-person-tag--more"
                  title={hiddenTags.map((it) => it.text).join(', ')}
                >
                  {`+${hiddenTags.length}`}
                </li>
              )}
            </ul>
          )}
          {isPerson && url && (
            <div className="ex-person-cta">
              <a href={url}>Профиль и CV <span className="ex-person-cta__arrow" aria-hidden="true">→</span></a>
            </div>
          )}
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
