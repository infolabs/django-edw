import React from 'react';
import {
  withGoogleMap,
  GoogleMap,
  Marker,
  InfoWindow,
} from 'react-google-maps';
import AbstractMap from 'components/BaseEntities/AbstractMap';
import { MAP_HEIGHT } from 'constants/Components';


function stripHash(color = 'FE7569') {
  return String(color).replace(/^#/, '');
}


const ProblemMap = withGoogleMap((props) => (
  <GoogleMap
    ref={props.onMapMounted}
    zoom={props.zoom}
    center={{ lat: props.lat, lng: props.lng }}
    defaultOptions={{ streetViewControl: false, scrollwheel: false }}
  >
    {props.markers.map((marker) => (
      <Marker
        position={marker.position}
        icon={marker.icon}
        shadow={marker.shadow}
        label={marker.label}
        key={marker.key}
        onClick={() => props.onMarkerClick(marker.key)}
      >
        {marker.showInfo && (
          <InfoWindow onCloseClick={() => props.onMarkerClose(marker.key)}>
            <div>{marker.info}</div>
          </InfoWindow>
        )}
      </Marker>
    ))}
  </GoogleMap>
));


export default class Map extends AbstractMap {
  state = {
    itemsChanged: false,
    activeMarkerKey: null,
  };

  handleMarkerClick = (markerKey) => {
    this.setState({ activeMarkerKey: markerKey });
  };

  handleMarkerClose = (markerKey) => {
    if (this.state.activeMarkerKey === markerKey)
      this.setState({ activeMarkerKey: null });
  };

  getMarkerIcon(pinColor = 'FE7569') {
    if (typeof google === 'undefined' || !google.maps)
      return undefined;
    const cleanHex = encodeURIComponent(stripHash(pinColor));
    return new google.maps.MarkerImage(
      `https://chart.apis.google.com/chart?chst=d_map_pin_letter&chld=%E2%80%A2|${cleanHex}`,
      new google.maps.Size(21, 34),
      new google.maps.Point(0, 0),
      new google.maps.Point(10, 34)
    );
  }

  getGroupMarkerIcon(label, pinColor = 'FE7569') {
    if (typeof google === 'undefined' || !google.maps)
      return undefined;
    return {
      path: google.maps.SymbolPath.CIRCLE,
      scale: 9 + label.length * 4,
      fillColor: '#' + stripHash(pinColor),
      fillOpacity: 1.0,
      strokeWeight: 1.5,
    };
  }

  getMarkerShadow() {
    if (typeof google === 'undefined' || !google.maps)
      return undefined;
    return new google.maps.MarkerImage(
      'https://chart.apis.google.com/chart?chst=d_map_pin_shadow',
      new google.maps.Size(40, 37),
      new google.maps.Point(0, 0),
      new google.maps.Point(12, 35)
    );
  }

  handleMapMounted = (map) => {
    this._map = map;
  };

  render() {
    const { items = [], loading, meta } = this.props;
    const { activeMarkerKey } = this.state;

    const entities_class = loading ? 'entities ex-state-loading' : 'entities';
    const geo_items = items.filter((item) => Boolean(item.extra && item.extra.geoposition));

    let min_lng = null,
      min_lat = null,
      max_lng = null,
      max_lat = null;
    const markers = [];

    for (let idx = 0; idx < geo_items.length; idx++) {
      const item = geo_items[idx];
      const coords = item.extra.geoposition.split(','),
        lng = parseFloat(coords[1]),
        lat = parseFloat(coords[0]);
      if (Number.isNaN(lat) || Number.isNaN(lng))
        continue;

      min_lng = min_lng != null && min_lng < lng ? min_lng : lng;
      max_lng = max_lng != null && max_lng > lng ? max_lng : lng;
      min_lat = min_lat != null && min_lat < lat ? min_lat : lat;
      max_lat = max_lat != null && max_lat > lat ? max_lat : lat;

      const pinColor = this.getPinColor(item);
      const markerKey = item.id != null ? String(item.id) : `geo-${idx}`;

      const marker = {
        key: markerKey,
        position: { lat, lng },
        info: this.assembleInfo(item, meta),
        showInfo: activeMarkerKey === markerKey,
      };

      if (item.extra && item.extra.group_size) {
        const label = item.extra.group_size.toString();
        marker.icon = this.getGroupMarkerIcon(label, pinColor);
        marker.label = label;
      } else {
        marker.icon = this.getMarkerIcon(pinColor);
        marker.shadow = this.getMarkerShadow();
      }

      markers.push(marker);
    }

    let map_lng = min_lng != null ? min_lng + (max_lng - min_lng) / 2 : 0,
      map_lat = min_lat != null ? min_lat + (max_lat - min_lat) / 2 : 0,
      zoomLevel = markers.length ? this.calculateZoom(min_lng, max_lng, min_lat, max_lat) : 0;

    if ((!markers.length || !this.state.itemsChanged) && this._map) {
      zoomLevel = this._map.getZoom();
      const center = this._map.getCenter();
      map_lat = center.lat();
      map_lng = center.lng();
    }

    if (!zoomLevel && !markers.length)
      return null;

    return (
      <div className={entities_class} ref={this.setAreaRef}>
        <ProblemMap
          markers={markers}
          lng={map_lng}
          lat={map_lat}
          zoom={zoomLevel}
          containerElement={<div style={{ height: MAP_HEIGHT }} />}
          mapElement={<div style={{ height: MAP_HEIGHT }} />}
          onMarkerClick={this.handleMarkerClick}
          onMarkerClose={this.handleMarkerClose}
          onMapMounted={this.handleMapMounted}
        />
      </div>
    );
  }
}
