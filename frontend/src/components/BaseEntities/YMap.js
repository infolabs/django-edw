/* global osmeRegions, ymaps */
import React from 'react';
import { withYMaps, YMaps, Map, Placemark } from 'react-yandex-maps';
import Color from 'color';

import AbstractMap from 'components/BaseEntities/AbstractMap';
import { MAP_HEIGHT } from 'constants/Components';


export const mapModules = [
  'control.FullscreenControl',
  'control.GeolocationControl',
  'control.ZoomControl',
];


export const markerModules = [
  'geoObject.addon.balloon',
];

export function addRegions(map, osmArray, osmRegion) {
  if (typeof osmeRegions === 'undefined' || !Array.isArray(osmArray))
    return;
  for (const osm of osmArray) {
    osmeRegions.geoJSON(osm.osmId, {
      quality: 3,
      postFilter(region) {
        return region.osmId === osm.osmId;
      },
    }, (data) => {
      const collection = osmeRegions.toYandex(data, ymaps);
      if (map != null)
        collection.add(map);
      osm._collection = collection;
      collection.setStyles(() => getRegionsStyle(osm, osmRegion));
    });
  }
}


function getRegionsStyle(osm, osmRegion) {
  const palette = Array.isArray(osm.colors) ? osm.colors : [osm.colors];
  const nm = palette.length;
  let fillColor;

  switch (osmRegion) {
    case 'avg':
      if (nm > 1) {
        let [r, g, b] = [0, 0, 0];
        for (const entry of palette) {
          const color = Color(entry).rgb().array();
          r += color[0];
          g += color[1];
          b += color[2];
        }
        fillColor = `rgba(${Math.round(r / nm)}, ${Math.round(g / nm)}, ${Math.round(b / nm)}, 0.3)`;
      } else {
        fillColor = palette[0];
      }
      break;

    case 'default-fill':
      fillColor = 'rgba(0, 255, 252, 0.05)';
      break;

    default:
      fillColor = palette[0];
  }

  return {
    strokeWidth: 1,
    strokeStyle: 'longdashdotdot',
    strokeColor: '#5CA5C1',
    fillColor,
  };
}


export class YMapInner extends AbstractMap {
  BALLOON_SELECTORS = [];

  setMapRef = (ref) => {
    this._map = ref;
    if (ref && !this.firstMapLoading && this.osmRegion) {
      this.firstMapLoading = true;
      addRegions(this._map, this.osmArray, this.osmRegion);
      this.osmArrayPrev = this.osmArray;
    }
  };

  static getMapConfig() {
    return {
      bounds: [[50.1, 30.2], [60.3, 20.4]],
      margin: 50,
      type: 'yandex#map',
      controls: [
        'fullscreenControl',
        'geolocationControl',
        'zoomControl',
      ],
      behaviors: [
        'drag',
        'dblClickZoom',
        'rightMouseButtonMagnifier',
        'multiTouch',
        'scrollZoom',
      ],
    };
  }

  _resolveMapConfig() {
    const fn = this.props.getMapConfig || this.constructor.getMapConfig || YMapInner.getMapConfig;
    return fn();
  }

  handleBalloonContentClick(_event, _selector, _entity) {
    // Subclass extension hook for custom balloon selectors
  }

  handleBalloonOpen(e1, marker) {
    const { actions, meta, descriptions } = this.props,
      data = marker.item,
      id = data.id,
      isGroup = Boolean(data.extra && data.extra.group_size);

    e1.get('target').balloon.events.add('click', (e2) => {
      this.handleInfoMouseClick(e2, data);
    });

    if (isGroup && !meta.alike && !descriptions.groups[id])
      actions.getEntityInfo(data, meta);

    if (!isGroup && !descriptions[id])
      actions.getEntityInfo(data);

    actions.showDescription(id);
  }

  handleBalloonClose(_e1, marker) {
    const { actions } = this.props;
    actions.hideDescription(marker.item.id);
  }

  componentDidMount() {
    super.componentDidMount();
    const dm = this.props.data_mart || {};
    this.osmRegion = dm.osm_region || null;
    this.notGroup = dm.not_group || null;
    this.yandexMapPreset = dm.yandex_map_preset || null;
    this.mapConfig = this._resolveMapConfig();

    if (this.notGroup === 'true')
      this.props.actions.setEntitiesNotGroup(true);

    if (!this.props.ymaps || !this.props.ymaps.templateLayoutFactory)
      return;

    const style = `width: {{ options.diameter }}px;
                   height: {{ options.diameter }}px;
                   line-height: {{ options.diameter }}px;
                   left: {{ options.offset.0 }}px;
                   top: {{ options.offset.1 }}px;
                   color: #3b4747;
                   position: relative;`;

    const circle = `
      <div style="${style}">
        <svg xmlns="http://www.w3.org/2000/svg"
             style="position: absolute;"
             width="100%" height="100%"
             viewBox="0 0 100 100">
           <circle cx="50" cy="50" r="40"
            stroke="{{ options.stroke }}"
            stroke-width="4"
            fill="{{ options.color }}"
            vector-effect="non-scaling-stroke"/>
        </svg>
        <div style="position: absolute; height: 100%; width: 100%; text-align: center;">
            {{ properties.iconContent }}
        </div>
      </div>
    `;

    const self = this;

    const makeBalloonLayout = (content, entity) => {
      const handleClick = (e) => {
        const t = e.currentTarget;
        const selectors = [t.nodeName];
        if (t.id)
          selectors.push('#' + t.id);
        if (t.className)
          selectors.push('.' + t.className);

        let selector = null;
        for (const s of selectors) {
          for (const ls of self.BALLOON_SELECTORS) {
            if (s.toUpperCase() === ls.toUpperCase())
              selector = ls;
          }
        }

        if (selector) {
          e.stopPropagation();
          e.preventDefault();
          self.handleBalloonContentClick(e, selector, entity);
        }
        return false;
      };

      const overrides = {
        build() {
          this.constructor.superclass.build.call(this);
          for (const s of self.BALLOON_SELECTORS) {
            const elements = this.getParentElement().querySelectorAll(s);
            for (const el of elements)
              el.addEventListener('click', handleClick);
          }
        },
        clear() {
          for (const s of self.BALLOON_SELECTORS) {
            const elements = this.getParentElement().querySelectorAll(s);
            for (const el of elements)
              el.removeEventListener('click', handleClick);
          }
          this.constructor.superclass.clear.call(this);
        },
      };
      return self.props.ymaps.templateLayoutFactory.createClass(content, overrides);
    };

    this.setState({
      circleLayout: this.props.ymaps.templateLayoutFactory.createClass(circle),
      makeBalloonLayout,
    });
  }

  adjustBounds(lng, lat, lngMin, lngMax, latMin, latMax) {
    lngMin = lngMin != null && lngMin < lng ? lngMin : lng;
    lngMax = lngMax != null && lngMax > lng ? lngMax : lng;
    latMin = latMin != null && latMin < lat ? latMin : lat;
    latMax = latMax != null && latMax > lat ? latMax : lat;
    return { lngMin, lngMax, latMin, latMax };
  }

  render() {
    const { items = [], meta, loading, descriptions } = this.props,
      geoItems = items.filter((item) => Boolean(item.extra && item.extra.geoposition));

    const entitiesClass = loading ? 'entities ex-ymap ex-state-loading' : 'entities ex-ymap';

    let lngMin = null,
      latMin = null,
      lngMax = null,
      latMax = null;
    const markers = [];
    this.osmArray = [];
    const osmAddrPattern = 'osm-id-';

    for (const item of geoItems) {
      const coords = item.extra.geoposition.split(','),
        lng = parseFloat(coords[1]),
        lat = parseFloat(coords[0]);
      if (Number.isNaN(lat) || Number.isNaN(lng))
        continue;

      ({ lngMin, lngMax, latMin, latMax } = this.adjustBounds(lng, lat, lngMin, lngMax, latMin, latMax));

      const isGroup = Boolean(item.extra && item.extra.group_size),
        colorItems = this.getGroupColor(item),
        { regionColor } = colorItems,
        pinColor = this.getPinColor(item),
        pinPreset = this.getPinPreset(item),
        descriptions_data = isGroup ? descriptions.groups : descriptions,
        description = descriptions_data ? descriptions_data[item.id] : undefined,
        balloonContent = this.assembleInfoHtml(item, meta, description);

      let osmId = null;
      for (const sm of item.short_characteristics || []) {
        for (const cl of sm.view_class || []) {
          if (cl.startsWith(osmAddrPattern)) {
            osmId = parseInt(cl.replace(osmAddrPattern, ''), 10);
            break;
          }
        }
        if (osmId)
          break;
      }

      if (osmId) {
        const existingOsm = this.osmArray.find((osm) => osm.osmId === osmId);
        if (!existingOsm) {
          this.osmArray.push({
            osmId,
            colors: [regionColor],
          });
        } else {
          existingOsm.colors.push(regionColor);
        }
      }

      const marker = {
        center: [lat, lng],
        properties: {
          balloonContent,
        },
        item,
        prefix: '',
      };

      if (isGroup) {
        const { groupColor, groupBorderColor } = colorItems;
        marker.prefix = 'group-';
        const label = item.extra.group_size.toString(),
          diameter = 17 + label.length * 12,
          radius = diameter / 2;
        marker.properties.iconContent = label;
        marker.options = {
          preset: { iconLayout: this.state.circleLayout },
          iconColor: groupColor,
          iconStroke: groupBorderColor,
          iconDiameter: diameter,
          iconOffset: [-radius / 2, -radius / 2],
          iconShape: {
            type: 'Circle',
            coordinates: [radius / 2, radius / 2],
            radius,
          },
          hideIconOnBalloonOpen: false,
        };
      } else if (pinPreset && this.yandexMapPreset === 'true') {
        marker.options = {
          preset: pinPreset,
          iconColor: pinColor,
          hideIconOnBalloonOpen: false,
        };
      } else {
        marker.options = {
          preset: 'islands#dotIcon',
          iconColor: pinColor,
          hideIconOnBalloonOpen: false,
        };
      }

      if (this.state.makeBalloonLayout)
        marker.options.balloonContentLayout = this.state.makeBalloonLayout(balloonContent, item);

      markers.push(marker);
    }

    const baseConfig = this.mapConfig || this._resolveMapConfig();
    const mapState = { ...baseConfig };

    if ((!markers.length || !this.state.itemsChanged) && this._map) {
      mapState.bounds = this._map.getBounds();
    } else if (markers.length === 1) {
      const dl = 0.0005;
      mapState.bounds = [[latMin - dl, lngMin - dl], [latMax + dl, lngMax + dl]];
    } else if (lngMin != null && latMin != null && lngMax != null && latMax != null) {
      const dl = Math.min(0.054 * Math.pow(latMax - latMin, 2), 0.1);
      mapState.bounds = [[latMin + dl, lngMin], [latMax, lngMax]];
    } else {
      mapState.bounds = YMapInner.getMapConfig().bounds;
    }

    if (this.state.itemsChanged && this._map)
      this._map.setBounds(mapState.bounds, { checkZoomRange: true });

    return (
      <div className={entitiesClass} ref={this.setAreaRef}>
        <Map
          style={{ height: MAP_HEIGHT }}
          state={mapState}
          options={{ suppressMapOpenBlock: true }}
          modules={mapModules}
          instanceRef={this.setMapRef}
        >
          {markers.map((marker, idx) => (
            <Placemark
              key={`${marker.prefix}${marker.item.id != null ? marker.item.id : idx}`}
              modules={markerModules}
              defaultGeometry={marker.center}
              properties={marker.properties}
              options={marker.options}
              onBalloonopen={(e) => this.handleBalloonOpen(e, marker)}
              onBalloonclose={(e) => this.handleBalloonClose(e, marker)}
            />
          ))}
        </Map>
      </div>
    );
  }
}


const YMapWrapped = withYMaps(YMapInner, true, ['templateLayoutFactory']);


export default function YMap(props) {
  return (
    <YMaps>
      <YMapWrapped {...props} />
    </YMaps>
  );
}
