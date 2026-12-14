import React from 'react';


const TILE_INDICES = [0, 1, 2, 3];
const LIST_WIDTHS = ['68%', '54%', '74%', '60%'];
const TABLE_INDICES = [0, 1, 2, 3, 4];


function getLoadingLabel() {
  return typeof gettext === 'function' ? gettext('Loading...') : 'Loading...';
}


export function renderTileSkeletonItems() {
  return TILE_INDICES.map((idx) => (
    <li
      key={`skeleton-tile-${idx}`}
      className="ex-catalog-item ex-skeleton-item ex-skeleton-tile"
      aria-hidden="true"
    >
      <div className="ex-catalog-item-block">
        <div className="ex-skeleton-box ex-skeleton-tile__thumb" />
        <div className="ex-skeleton-box ex-skeleton-line ex-skeleton-line--title" />
        <div className="ex-skeleton-box ex-skeleton-line ex-skeleton-line--meta" />
        <div className="ex-skeleton-chips">
          <span className="ex-skeleton-box ex-skeleton-chip" />
          <span className="ex-skeleton-box ex-skeleton-chip ex-skeleton-chip--short" />
        </div>
      </div>
    </li>
  ));
}


export function renderListSkeletonItems() {
  return LIST_WIDTHS.map((titleWidth, idx) => (
    <div
      key={`skeleton-list-${idx}`}
      className="ex-catalog-item list-item ex-skeleton-item ex-skeleton-list-item"
      aria-hidden="true"
    >
      <div className="ex-catalog-item-block">
        <div
          className="ex-skeleton-box ex-skeleton-line ex-skeleton-line--title"
          style={{ width: titleWidth }}
        />
        <div className="ex-skeleton-box ex-skeleton-line" />
        <div className="ex-skeleton-box ex-skeleton-line ex-skeleton-line--short" />
      </div>
    </div>
  ));
}


export function renderTableSkeletonRows(colCount = 4) {
  const safeCols = Math.max(1, colCount);
  const cols = [];
  for (let c = 0; c < safeCols; c++)
    cols.push(c);

  return TABLE_INDICES.map((rowIdx) => (
    <tr
      key={`skeleton-row-${rowIdx}`}
      className="ex-skeleton-item ex-skeleton-table-row"
      aria-hidden="true"
    >
      {cols.map((colIdx) => (
        <td key={`skeleton-cell-${rowIdx}-${colIdx}`}>
          <span
            className={
              colIdx === 0
                ? 'ex-skeleton-box ex-skeleton-line ex-skeleton-line--title'
                : 'ex-skeleton-box ex-skeleton-line ex-skeleton-line--meta'
            }
          />
        </td>
      ))}
    </tr>
  ));
}


export default function EntitiesSkeleton({ mode = 'tile', colCount = 4 }) {
  const label = getLoadingLabel();

  if (mode === 'list') {
    return (
      <div
        className="entities list-items ex-state-loading ex-state-skeleton"
        role="status"
        aria-busy="true"
        aria-label={label}
      >
        {renderListSkeletonItems()}
      </div>
    );
  }

  if (mode === 'table') {
    return (
      <div
        className="ex-base-table ex-state-loading ex-state-skeleton"
        role="status"
        aria-busy="true"
        aria-label={label}
      >
        <table className="table">
          <tbody>
            {renderTableSkeletonRows(colCount)}
          </tbody>
        </table>
      </div>
    );
  }

  return (
    <ul
      className="entities ex-tiles ex-state-loading ex-state-skeleton"
      role="status"
      aria-busy="true"
      aria-label={label}
    >
      {renderTileSkeletonItems()}
    </ul>
  );
}
