import {connect} from 'react-redux';
import {bindActionCreators} from 'redux';
import React, {PureComponent} from 'react';
import Actions from '../actions/index';
import TermsTreeItem from './TermsTreeItem';
import DateRangeFilter, {resolveDateFilterMode} from './DateRangeFilter';
import parseRequestParams from 'utils/parseRequestParams';
import {setDatamartHash, setDateRangeHash, getDatamartsData, resolveInitialDateRange} from '../utils/locationHash';
import {CALENDAR_TERM_SLUGS} from '../constants/TermsTree';
import tr from '../utils/i18n';


const CALENDAR_SLUG_SET = new Set(CALENDAR_TERM_SLUGS || ['added-year', 'added-month', 'added-day']);
export const FACET_SEARCH_MIN_TERMS = 10;

function hasViewClassToken(node, token) {
  if (!node || !node.view_class)
    return false;
  return String(node.view_class).split(/\s+/).includes(token);
}

export function treeHasCalendarTerms(node) {
  if (!node)
    return false;
  if (node.isVisible && node.isVisible() && CALENDAR_SLUG_SET.has(String(node.slug || '')))
    return true;
  return Array.isArray(node.children) && node.children.some((ch) => treeHasCalendarTerms(ch));
}

export function countSelectableTerms(node, hideCalendarTerms = false) {
  if (!node)
    return 0;
  if (hideCalendarTerms && CALENDAR_SLUG_SET.has(String(node.slug || '')))
    return 0;
  if (hasViewClassToken(node, 'hide-in-tree'))
    return 0;

  let total = 0;
  const isVisible = Boolean(node.isVisible && node.isVisible());
  const isGroupHeader = Boolean(node.isLimbOrAnd && node.isLimbOrAnd());
  if (isVisible && !isGroupHeader)
    total += 1;

  if (!hasViewClassToken(node, 'hide-children-in-tree') && Array.isArray(node.children)) {
    for (const child of node.children) {
      total += countSelectableTerms(child, hideCalendarTerms);
    }
  }
  return total;
}


function isArraysEqual(a, b) {
  if (a === b)
    return true;
  if (a == null || b == null)
    return false;
  if (a.length !== b.length)
    return false;

  for (let i = 0; i < a.length; ++i) {
    if (a[i] !== b[i])
      return false;
  }
  return true;
}


class TermsTree extends PureComponent {
  componentDidMount() {
    const {entry_points, entry_point_id} = this.props;
    const entry = (entry_points && entry_points[String(entry_point_id)]) || {};
    const {term_ids} = parseRequestParams(entry.request_params || []);
    const posIds = (term_ids || []).filter((id) => Number(id) > 0);

    const initDate = resolveInitialDateRange(entry_point_id);
    if (initDate && (initDate.date_from || initDate.date_to) && this.props.actions.setDateRange) {
      this.props.actions.setDateRange(initDate.date_from || '', initDate.date_to || '');
    }

    this.props.actions.notifyLoadingTerms();
    this.props.actions.readTree(entry_point_id, posIds);
  }

  componentDidUpdate(prevProps) {
    const {entry_points, entry_point_id, terms, metaRequestOptions, metaSubjIds} = this.props;
    const tagged_current = prevProps.terms.tagged;
    const tagged_next = terms.tagged;
    const prevDateRange = (prevProps.terms && prevProps.terms.dateRange) || {dateFrom: '', dateTo: ''};
    const nextDateRange = (terms && terms.dateRange) || {dateFrom: '', dateTo: ''};

    const termsChanged = !isArraysEqual(tagged_current.items, tagged_next.items);
    const dateChanged = prevDateRange.dateFrom !== nextDateRange.dateFrom || prevDateRange.dateTo !== nextDateRange.dateTo;

    if (termsChanged || dateChanged) {
      const entry = (entry_points && entry_points[String(entry_point_id)]) || {};
      const {subj_ids: subj_req_ids, options_arr} = parseRequestParams(entry.request_params || []);
      const subj_ids = metaSubjIds || subj_req_ids;

      const datamartData = getDatamartsData()[entry_point_id];
      const fromHash = Boolean(
        termsChanged &&
        !tagged_current.items.length &&
        datamartData &&
        Array.isArray(datamartData.terms) &&
        datamartData.terms.length
      );
      const effectiveItems = fromHash ? datamartData.terms.slice() : tagged_next.items.slice();
      const positiveTreeItems = effectiveItems.filter((id) => Number(id) > 0);
      const excludedTreeItems = effectiveItems
        .filter((id) => Number(id) < 0)
        .map((id) => Math.abs(Number(id)));
      const baseRequestOptions = {...(metaRequestOptions || {})};

      const effDateFrom = fromHash && datamartData.date_from ? datamartData.date_from : nextDateRange.dateFrom;
      const effDateTo = fromHash && datamartData.date_to ? datamartData.date_to : nextDateRange.dateTo;
      if (effDateFrom)
        baseRequestOptions.date_from = effDateFrom;
      else
        delete baseRequestOptions.date_from;
      if (effDateTo)
        baseRequestOptions.date_to = effDateTo;
      else
        delete baseRequestOptions.date_to;

      if (termsChanged && tagged_current.items.length)
        setDatamartHash(entry_point_id, effectiveItems, baseRequestOptions.offset);
      if (dateChanged)
        setDateRangeHash(entry_point_id, nextDateRange.dateFrom, nextDateRange.dateTo, 0);

      if (termsChanged && (!tagged_next.isInCache() || fromHash)) {
        this.props.actions.notifyLoadingTerms();
        const func = fromHash ? this.props.actions.loadTree : this.props.actions.reloadTree;
        func(entry_point_id, positiveTreeItems, excludedTreeItems);
      }

      if ((termsChanged && (!tagged_next.entities_ignore || fromHash)) || dateChanged) {
        delete baseRequestOptions.alike;
        baseRequestOptions.terms = effectiveItems;
        baseRequestOptions.offset = fromHash ? (datamartData.offset || 0) : 0;

        this.props.actions.notifyLoadingEntities();
        this.props.actions.getEntities({
          mart_id: entry_point_id,
          options_obj: baseRequestOptions,
          options_arr,
          subj_ids,
        });
      }
    }
  }

  handleSearchChange = (e) => {
    this.props.actions.setTreeFilterQuery(e.target.value);
  };

  handleSearchClear = () => {
    this.props.actions.setTreeFilterQuery('');
  };

  handleResetAll = () => {
    if (this.props.actions && this.props.actions.resetAllTerms) {
      this.props.actions.resetAllTerms();
    }
  };

  handleDateRangeChange = (nextFrom, nextTo) => {
    if (this.props.actions && this.props.actions.setDateRange) {
      this.props.actions.setDateRange(nextFrom, nextTo);
    }
  };

  getDateFilterMode() {
    const {terms, component_attrs, dataMartMeta} = this.props;
    return resolveDateFilterMode({
      component_attrs,
      dataMartMeta,
      hideSidebar: false,
      treeHasCalendar: treeHasCalendarTerms(terms && terms.tree && terms.tree.root),
    });
  }

  isDateFilterEnabled() {
    return this.getDateFilterMode() !== 'off';
  }

  getActiveFilterCount() {
    const {terms} = this.props;
    const tagged = terms && terms.tagged;
    const dateRange = (terms && terms.dateRange) || {};
    const hash = (terms && terms.tree && terms.tree.hash) || {};
    let count = (dateRange.dateFrom || dateRange.dateTo) ? 1 : 0;
    if (!tagged || !Array.isArray(tagged.items))
      return count;
    for (const signedId of tagged.items) {
      const absId = Math.abs(Number(signedId));
      if (!absId) continue;
      if (signedId < 0) {
        count += 1;
      } else {
        const node = hash[absId];
        if (
          node &&
          node.isVisible &&
          node.isVisible() &&
          !node.isLimbOrAnd() &&
          !(tagged.baseline && tagged.baseline[absId]) &&
          Boolean(tagged[absId])
        ) {
          count += 1;
        }
      }
    }
    return count;
  }

  render() {
    const {terms, actions, dataMartMeta} = this.props,
      term = terms.tree.root,
      {details, tagged, expanded, infoExpanded, realPotential, filterQuery = '', dateRange = {}} = terms,
      {loading} = terms.tree;

    const hasTerms = Boolean(term && Array.isArray(term.children) && term.children.length > 0);
    const isColdLoading = Boolean(loading && !hasTerms);
    const activeFilterCount = this.getActiveFilterCount();
    const dateFilterMode = this.getDateFilterMode();
    const hideCalendar = dateFilterMode !== 'off';
    const showSidebarDateFilter = dateFilterMode === 'sidebar';
    const {component_attrs} = this.props;
    const labelOverride = (component_attrs && component_attrs['data-date-label']) || '';
    const showHistogram = !(component_attrs && (component_attrs['data-date-histogram'] === 'false' || component_attrs['data-date-histogram'] === false));
    const facetSearchAttr = component_attrs && component_attrs['data-facet-search'];
    const selectableTermCount = hasTerms ? countSelectableTerms(term, hideCalendar) : 0;
    const showFacetSearch = hasTerms && (
      facetSearchAttr === 'true' || facetSearchAttr === true || facetSearchAttr === 'always'
        ? true
        : (facetSearchAttr === 'false' || facetSearchAttr === false || facetSearchAttr === 'off'
          ? false
          : (Boolean(filterQuery) || selectableTermCount > FACET_SEARCH_MIN_TERMS))
    );

    let tree = null;
    if (isColdLoading) {
      const skeletonWidths = ['76%', '62%', '84%', '54%', '70%'];
      tree = skeletonWidths.map((width, idx) => (
        <li key={`skeleton-term-${idx}`} className="ex-skeleton-term" aria-hidden="true">
          <span className="ex-skeleton-box ex-skeleton-term__icon" />
          <span className="ex-skeleton-box ex-skeleton-term__label" style={{width}} />
        </li>
      ));
    } else if (term) {
      tree = (
        <TermsTreeItem
          key={term.id ?? 'root'}
          term={term}
          details={details}
          tagged={tagged}
          expanded={expanded}
          infoExpanded={infoExpanded}
          realPotential={realPotential}
          filterQuery={filterQuery}
          hideCalendarTerms={hideCalendar}
          actions={actions}
        />
      );
    }

    const ul_class = loading
      ? (isColdLoading ? 'terms-tree ex-state-loading ex-state-skeleton' : 'terms-tree ex-state-loading')
      : 'terms-tree';

    const searchPlaceholder = tr('Search rubrics...');
    const clearSearchLabel = tr('Clear search');

    return (
      <aside className="dm-sidebar" aria-label={tr('Rubricator')}>
        {activeFilterCount > 0 && (
          <div className="dm-sidebar-reset-row">
            <span className="dm-sidebar-reset-count">
              {tr('Selected')}: <strong>{activeFilterCount}</strong>
            </span>
            <button type="button" className="dm-sidebar-reset-btn" onClick={this.handleResetAll}>
              {tr('Reset')}
            </button>
          </div>
        )}
        {showSidebarDateFilter && (
          <DateRangeFilter
            layout="sidebar"
            labelOverride={labelOverride}
            showHistogram={showHistogram}
            dateBounds={dataMartMeta && dataMartMeta.date_bounds}
            dateFrom={dateRange.dateFrom || ''}
            dateTo={dateRange.dateTo || ''}
            onChange={this.handleDateRangeChange}
          />
        )}
        {showFacetSearch && (
          <div className="dm-facet-search-wrap">
            <div className="dm-facet-search-box">
              <input
                type="search"
                className="dm-facet-search"
                value={filterQuery}
                onChange={this.handleSearchChange}
                placeholder={searchPlaceholder}
                aria-label={searchPlaceholder}
                autoComplete="off"
              />
              {filterQuery && (
                <button
                  type="button"
                  className="dm-facet-search-clear"
                  onClick={this.handleSearchClear}
                  title={clearSearchLabel}
                  aria-label={clearSearchLabel}
                >
                  ×
                </button>
              )}
            </div>
          </div>
        )}
        <ul
          className={ul_class}
          role={isColdLoading ? 'status' : undefined}
          aria-busy={loading ? 'true' : undefined}
        >
          {tree}
        </ul>
      </aside>
    );
  }
}


function mapState(state) {
  const meta = state.entities && state.entities.items && state.entities.items.meta;
  return {
    terms: state.terms,
    metaRequestOptions: meta ? meta.request_options : undefined,
    metaSubjIds: meta ? meta.subj_ids : undefined,
    dataMartMeta: meta ? meta.data_mart : undefined,
  };
}


function mapDispatch(dispatch) {
  return {
    actions: bindActionCreators(Actions, dispatch),
    dispatch,
  };
}


export default connect(mapState, mapDispatch)(TermsTree);
