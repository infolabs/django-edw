import React, { Component } from 'react';
import marked from 'utils/marked';
import Color from 'color';


function latRad(lat) {
  const sin = Math.sin((lat * Math.PI) / 180);
  const radX2 = Math.log((1 + sin) / (1 - sin)) / 2;
  return Math.max(Math.min(radX2, Math.PI), -Math.PI) / 2;
}


function zoom(mapPx, worldPx, fraction) {
  if (!fraction || fraction <= 0)
    return 16;
  return Math.floor(Math.log(mapPx / worldPx / fraction) / Math.LN2);
}


function escapeHtml(value) {
  if (value === null || value === undefined)
    return '';
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}


export default class AbstractMap extends Component {
  _map = null;
  _DO_CLICK_ON_BALLOON = true;

  state = {
    itemsChanged: false,
  };

  componentDidUpdate(prevProps, prevState) {
    const itemsChanged = this.props.items !== prevProps.items;
    if (prevState.itemsChanged !== itemsChanged)
      this.setState({ itemsChanged });
  }

  setAreaRef = (area) => {
    this._area = area;
  };

  getAreaNode() {
    return this._area || null;
  }

  componentDidMount() {
    this.setState({
      div: this.getAreaNode(),
    });
  }

  calculateZoom(west, east, south, north) {
    if (west == null || east == null || south == null || north == null)
      return 10;

    let width = 600,
      height = 400;

    const div = this.state.div || this.getAreaNode();
    if (div) {
      width = div.clientWidth || width;
      height = div.clientHeight || height;
    }

    const WORLD_DIM = { height: 256, width: 256 },
      ZOOM_MAX = 16;

    const latFraction = (latRad(north) - latRad(south)) / Math.PI,
      lngDiff = east - west,
      lngFraction = (lngDiff < 0 ? lngDiff + 360 : lngDiff) / 360,
      latZoom = zoom(height, WORLD_DIM.height, latFraction),
      lngZoom = zoom(width, WORLD_DIM.width, lngFraction);

    return Math.min(latZoom, lngZoom, ZOOM_MAX);
  }

  getColorFromMarks(item, pattern) {
    for (const sm of item.short_marks || []) {
      for (const cl of sm.view_class || []) {
        if (cl.startsWith(pattern)) {
          const color = cl.replace(pattern, '').toUpperCase();
          return `#${color}`;
        }
      }
    }
    return null;
  }

  _getPinColor(item) {
    return this.getColorFromMarks(item, 'pin-color-') || '#CECECE';
  }

  getPinColor(item) {
    return this._getPinColor(item);
  }

  _getGroupColor(item) {
    const DEFAULT_GROUP_COLOR = '#fff';
    const groupColor = this.getColorFromMarks(item, 'group-pin-color-') || DEFAULT_GROUP_COLOR;
    const regionColor = 'rgba(0,0,0,0)';
    const groupBorderColor =
      this.getColorFromMarks(item, 'group-border-color-') || Color(groupColor).darken(0.5);

    return { groupColor, groupBorderColor, regionColor };
  }

  getGroupColor(item) {
    return this._getGroupColor(item);
  }

  convertSnakeToCamelCase(str) {
    const words = str.split('_');
    for (let i = 1; i < words.length; i++) {
      words[i] = words[i].charAt(0).toUpperCase() + words[i].slice(1);
    }
    return words.join('');
  }

  _getPinPreset(item) {
    let pinPreset = 'islands#blueDotIcon';
    const presetPattern = 'yandex-preset-';
    for (const sm of item.short_marks || []) {
      for (const cl of sm.view_class || []) {
        if (cl.startsWith(presetPattern)) {
          pinPreset = cl.replace(presetPattern, '');
          return this.convertSnakeToCamelCase(pinPreset);
        }
      }
    }
    return pinPreset;
  }

  getPinPreset(item) {
    return this._getPinPreset(item);
  }

  handleInfoMouseClick(_e, data) {
    if (!this._DO_CLICK_ON_BALLOON)
      return;

    const { actions, meta } = this.props;
    if (data.extra && data.extra.group_size) {
      actions.notifyLoadingEntities();
      actions.expandGroup(data.id, meta);
    }
  }

  assembleInfoVars(item, meta, description) {
    const extra = item.extra || {};
    const url = extra.url ? extra.url : item.entity_url,
      marks = description ? (description.marks || []) : (item.short_marks || []),
      characteristics = description ? (description.characteristics || []) : (item.short_characteristics || []);
    const title = extra.group_size && !(meta && meta.alike) ? extra.group_name : item.entity_name;

    let media = item.media || '';
    let header = <a href={url}>{title}</a>;
    let headerHtml = `<a href="${escapeHtml(url)}">${escapeHtml(title)}</a>`;
    if (extra.group_size) {
      media = media.replace(/<a\b[^>]*>/gi, '').replace(/<\/a>/gi, '');
      header = title;
      headerHtml = escapeHtml(title);
    }
    return { marks, characteristics, media, header, headerHtml };
  }

  exRibbons(marks = []) {
    return (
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
    );
  }

  exAttrs(characteristics = [], extra) {
    const annotations = {};
    if (extra && typeof extra === 'object') {
      for (const [key, val] of Object.entries(extra)) {
        if (val && typeof val === 'object' && 'name' in val && 'value' in val)
          annotations[key] = val;
      }
    }

    return (
      <ul className="ex-attrs">
        {characteristics.map((child, i) => {
          const vals = child.values || [];
          const text = vals.length < 5
            ? vals.join('; ')
            : `${vals.slice(0, 5).join('; ')}...`;
          return (
            <li
              data-path={child.path}
              key={child.path || i}
              data-view-class={(child.view_class || []).join(' ')}
            >
              <strong>{child.name}:</strong>&nbsp;
              {text}
            </li>
          );
        })}
        {Object.keys(annotations).map((key) => (
          <li className="annotation" key={key} data-view-class={key}>
            <strong>{annotations[key].name}:&nbsp;</strong>
            {Array.isArray(annotations[key].value)
              ? annotations[key].value.map((val, k) => <span key={k}>{val};&nbsp;</span>)
              : <span>{annotations[key].value}</span>}
          </li>
        ))}
      </ul>
    );
  }

  exTags(marks = []) {
    return (
      <ul className="ex-tags">
        {marks.map((child, i) => (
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

  assembleInfo(item, meta, description) {
    const { marks, characteristics, media, header } = this.assembleInfoVars(item, meta, description),
      exRibbons = this.exRibbons(marks),
      exAttrs = this.exAttrs(characteristics, item.extra),
      exTags = this.exTags(marks),
      isGroup = Boolean(item.extra && item.extra.group_size);

    return (
      <div
        className={isGroup ? 'ex-map-info ex-catalog-item-variants' : 'ex-map-info'}
        style={isGroup ? { cursor: 'pointer' } : undefined}
      >
        <div className="ex-map-img" dangerouslySetInnerHTML={{ __html: marked(media, { sanitize: false }) }} />
        {exRibbons}
        <div className="ex-map-descr">
          <h5>{header}</h5>
          {exAttrs}
          {exTags}
        </div>
      </div>
    );
  }

  // Lightweight client-side HTML serializer for Yandex Maps balloons — avoids pulling
  // the entire `react-dom/server` bundle (~50 KB) into the browser bundle.
  assembleInfoHtml(item, meta, description) {
    const { marks, characteristics, media, headerHtml } = this.assembleInfoVars(item, meta, description);
    const isGroup = Boolean(item.extra && item.extra.group_size);
    const rootClass = isGroup ? 'ex-map-info ex-catalog-item-variants' : 'ex-map-info';
    const rootStyle = isGroup ? ' style="cursor:pointer"' : '';
    const mediaHtml = marked(media, { sanitize: false });

    const ribbonsHtml = marks.map((child) => {
      const vc = escapeHtml((child.view_class || []).join(' '));
      const vals = escapeHtml((child.values || []).join(', '));
      return `<li class="ex-wrap-ribbon" data-name="${escapeHtml(child.name)}" data-path="${escapeHtml(child.path)}" data-view-class="${vc}"><div class="ex-ribbon">${vals}</div></li>`;
    }).join('');

    const charsHtml = characteristics.map((child) => {
      const vals = child.values || [];
      const text = vals.length < 5 ? vals.join('; ') : `${vals.slice(0, 5).join('; ')}...`;
      const vc = escapeHtml((child.view_class || []).join(' '));
      return `<li data-path="${escapeHtml(child.path)}" data-view-class="${vc}"><strong>${escapeHtml(child.name)}:</strong>&nbsp;${escapeHtml(text)}</li>`;
    }).join('');

    let annotationsHtml = '';
    if (item.extra && typeof item.extra === 'object') {
      for (const [key, val] of Object.entries(item.extra)) {
        if (val && typeof val === 'object' && 'name' in val && 'value' in val) {
          const valHtml = Array.isArray(val.value)
            ? val.value.map((v) => `<span>${escapeHtml(v)};&nbsp;</span>`).join('')
            : `<span>${escapeHtml(val.value)}</span>`;
          annotationsHtml += `<li class="annotation" data-view-class="${escapeHtml(key)}"><strong>${escapeHtml(val.name)}:&nbsp;</strong>${valHtml}</li>`;
        }
      }
    }

    const tagsHtml = marks.map((child) => {
      const vc = escapeHtml((child.view_class || []).join(' '));
      const vals = escapeHtml((child.values || []).join(', '));
      return `<li class="ex-tag" data-name="${escapeHtml(child.name)}" data-path="${escapeHtml(child.path)}" data-view-class="${vc}"><i class="fa fa-tag"></i>&nbsp;${vals}</li>`;
    }).join('');

    return (
      `<div class="${rootClass}"${rootStyle}>` +
      `<div class="ex-map-img">${mediaHtml}</div>` +
      `<ul class="ex-ribbons">${ribbonsHtml}</ul>` +
      `<div class="ex-map-descr"><h5>${headerHtml}</h5>` +
      `<ul class="ex-attrs">${charsHtml}${annotationsHtml}</ul>` +
      `<ul class="ex-tags">${tagsHtml}</ul>` +
      `</div></div>`
    );
  }
}
