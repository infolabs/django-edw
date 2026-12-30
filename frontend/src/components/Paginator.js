import React, { PureComponent } from 'react';
import { connect } from 'react-redux';
import { bindActionCreators } from 'redux';
import Actions from '../actions/index';
import { setOffset } from '../utils/locationHash';
import parseRequestParams from 'utils/parseRequestParams';
import tr from '../utils/i18n';


const PAGINATOR_OBJECT_ARRS_KEY = 'dm-paginator-object-arrs';


function range(start = 0, stop, step = 1) {
  const ret = [];
  const cur = stop === undefined ? 0 : start;
  const max = stop === undefined ? start : stop;
  for (let i = cur; step < 0 ? i > max : i < max; i += step)
    ret.push(i);
  return ret;
}


function mergeGlobalPaginatorOptions(baseOptionsArr, datamartKey) {
  const next = Array.isArray(baseOptionsArr) ? baseOptionsArr.slice() : [];
  if (!datamartKey || typeof window === 'undefined')
    return next;

  const globalStore = window._global_singleton_instance;
  const extraItems =
    globalStore &&
    globalStore[PAGINATOR_OBJECT_ARRS_KEY] &&
    globalStore[PAGINATOR_OBJECT_ARRS_KEY][datamartKey];

  if (!Array.isArray(extraItems))
    return next;

  for (const item of extraItems) {
    if (typeof item !== 'string')
      continue;
    const eqIdx = item.indexOf('=');
    if (eqIdx > 0) {
      const keyPrefix = `${item.slice(0, eqIdx).trim()}=`;
      for (let idx = next.length - 1; idx >= 0; idx--) {
        if (next[idx].startsWith(keyPrefix))
          next.splice(idx, 1);
      }
      next.push(item);
    }
  }
  return next;
}


class Paginator extends PureComponent {
  resolveOptionsArr() {
    const { entry_points, entry_point_id } = this.props;
    const entry = (entry_points && entry_points[entry_point_id]) || {};
    const { options_arr } = parseRequestParams(entry.request_params || []);
    return mergeGlobalPaginatorOptions(options_arr, entry.key);
  }

  handleNextClick = (e) => {
    e.preventDefault();
    e.stopPropagation();
    const { offset, limit } = this.props.meta;
    this.getEntities(offset + limit);
  };

  handlePrevClick = (e) => {
    e.preventDefault();
    e.stopPropagation();
    const { offset, limit } = this.props.meta;
    this.getEntities(Math.max(0, offset - limit));
  };

  handlePageClick(e, n) {
    e.preventDefault();
    e.stopPropagation();
    const { limit } = this.props.meta;
    this.getEntities(limit * (n - 1));
  }

  getEntities(offset) {
    const { entry_point_id, meta, actions } = this.props;
    const { subj_ids, request_options } = meta;
    const options = { ...(request_options || {}), offset };
    setOffset(entry_point_id, options.offset);

    const options_arr = this.resolveOptionsArr();
    actions.notifyLoadingEntities();
    actions.getEntities({
      mart_id: entry_point_id,
      options_obj: options,
      options_arr,
      subj_ids,
    });
  }

  render() {
    const { meta, hide_page_numbers } = this.props;
    if (!meta)
      return <div/>;

    // Digg-style pagination settings
    const leadingPageRangeDisplayed = 8,
      trailingPageRangeDisplayed = 8,
      leadingPageRange = 6,
      trailingPageRange = 6,
      numPagesOutsideRange = 2,
      adjacentPages = 2;

    const { limit, offset, count } = meta;
    if (!(limit && count))
      return <div/>;

    const currentPage = Math.floor(offset / limit) + 1;
    const numPages = Math.ceil(count / limit);
    if (numPages < 2)
      return <div/>;

    let inLeadingRange = false,
      inTrailingRange = false,
      pagesOutsideLeadingRange = [],
      pagesOutsideTrailingRange = [],
      pageNumbers;

    if (numPages <= leadingPageRangeDisplayed + numPagesOutsideRange + 1) {
      inLeadingRange = inTrailingRange = true;
      pageNumbers = range(1, numPages + 1).filter((n) => n > 0 && n <= numPages);
    } else if (currentPage <= leadingPageRange) {
      inLeadingRange = true;
      pageNumbers = range(1, leadingPageRangeDisplayed + 1).filter((n) => n > 0 && n <= numPages);
      pagesOutsideLeadingRange = range(0, -1 * numPagesOutsideRange, -1).map((n) => n + numPages);
    } else if (currentPage > numPages - trailingPageRange) {
      inTrailingRange = true;
      pageNumbers = range(numPages - trailingPageRangeDisplayed + 1, numPages + 1).filter(
        (n) => n > 0 && n <= numPages
      );
      pagesOutsideTrailingRange = range(0, numPagesOutsideRange).map((n) => n + 1);
    } else {
      pageNumbers = range(currentPage - adjacentPages, currentPage + adjacentPages + 1).filter(
        (n) => n > 0 && n <= numPages
      );
      pagesOutsideLeadingRange = range(0, -1 * numPagesOutsideRange, -1).map((n) => n + numPages);
      pagesOutsideTrailingRange = range(0, numPagesOutsideRange).map((n) => n + 1);
    }

    const hasNext = currentPage < numPages;
    const hasPrevious = currentPage > 1;

    const previous = hasPrevious ? (
      <li key="prev" onClick={this.handlePrevClick}>
        <a href="#" aria-label={tr('Previous page')}><i className="ex-icon-chevron-left" aria-hidden="true"/></a>
      </li>
    ) : (
      <li key="prev" className="ex-disabled">
        <span aria-disabled="true" aria-label={tr('Previous page')}><i className="ex-icon-chevron-left" aria-hidden="true"/></span>
      </li>
    );

    let pages = [];
    if (!hide_page_numbers) {
      if (!inLeadingRange) {
        for (const n of pagesOutsideTrailingRange) {
          pages.push(
            <li key={n} onClick={(e) => this.handlePageClick(e, n)}>
              <a href="#">{n}</a>
            </li>
          );
        }
        pages.push(<li key="lead-sep"><span className="ex-separator" aria-hidden="true">…</span></li>);
      }

      for (const n of pageNumbers) {
        if (currentPage === n) {
          pages.push(<li key={n} className="ex-active"><span aria-current="page">{n}</span></li>);
        } else {
          pages.push(
            <li key={n} onClick={(e) => this.handlePageClick(e, n)}>
              <a href="#">{n}</a>
            </li>
          );
        }
      }

      if (!inTrailingRange) {
        pages.push(<li key="trail-sep"><span className="ex-separator" aria-hidden="true">…</span></li>);
        for (const n of pagesOutsideLeadingRange.slice().reverse()) {
          pages.push(
            <li key={n} onClick={(e) => this.handlePageClick(e, n)}>
              <a href="#">{n}</a>
            </li>
          );
        }
      }
    }

    const next = hasNext ? (
      <li key="next" onClick={this.handleNextClick}>
        <a href="#" aria-label={tr('Next page')}><i className="ex-icon-chevron-right" aria-hidden="true"/></a>
      </li>
    ) : (
      <li key="next" className="ex-disabled">
        <span aria-disabled="true" aria-label={tr('Next page')}><i className="ex-icon-chevron-right" aria-hidden="true"/></span>
      </li>
    );

    return (
      <nav className="ex-catalog-pagination" aria-label={tr('Pagination')}>
        <ul className="ex-pagination">
          {previous}
          {pages}
          {next}
        </ul>
      </nav>
    );
  }
}

function mapState(state) {
  return {
    meta: state.entities && state.entities.items && state.entities.items.meta,
  };
}

function mapDispatch(dispatch) {
  return {
    actions: bindActionCreators(Actions, dispatch),
    dispatch,
  };
}

export default connect(mapState, mapDispatch)(Paginator);
