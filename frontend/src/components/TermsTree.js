import {connect} from 'react-redux';
import {bindActionCreators} from 'redux';
import React, {PureComponent} from 'react';
import Actions from '../actions/index';
import TermsTreeItem from './TermsTreeItem';
import parseRequestParams from 'utils/parseRequestParams';
import {setDatamartHash, getDatamartsData} from '../utils/locationHash';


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

    this.props.actions.notifyLoadingTerms();
    this.props.actions.readTree(entry_point_id, posIds);
  }

  componentDidUpdate(prevProps) {
    const {entry_points, entry_point_id, terms, metaRequestOptions, metaSubjIds} = this.props;
    const tagged_current = prevProps.terms.tagged;
    const tagged_next = terms.tagged;

    if (!isArraysEqual(tagged_current.items, tagged_next.items)) {
      const entry = (entry_points && entry_points[String(entry_point_id)]) || {};
      const {subj_ids: subj_req_ids, options_arr} = parseRequestParams(entry.request_params || []);
      const subj_ids = metaSubjIds || subj_req_ids;

      const datamartData = getDatamartsData()[entry_point_id];
      const fromHash = Boolean(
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

      if (tagged_current.items.length)
        setDatamartHash(entry_point_id, effectiveItems, baseRequestOptions.offset);

      if (!tagged_next.isInCache() || fromHash) {
        this.props.actions.notifyLoadingTerms();
        const func = fromHash ? this.props.actions.loadTree : this.props.actions.reloadTree;
        func(entry_point_id, positiveTreeItems, excludedTreeItems);
      }

      if (!tagged_next.entities_ignore || fromHash) {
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

  render() {
    const {terms, actions} = this.props,
      term = terms.tree.root,
      {details, tagged, expanded, infoExpanded, realPotential, filterQuery = ''} = terms,
      {loading} = terms.tree;

    const hasTerms = Boolean(term && Array.isArray(term.children) && term.children.length > 0);
    const isColdLoading = Boolean(loading && !hasTerms);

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
          actions={actions}
        />
      );
    }

    const ul_class = loading
      ? (isColdLoading ? 'terms-tree ex-state-loading ex-state-skeleton' : 'terms-tree ex-state-loading')
      : 'terms-tree';

    const searchPlaceholder = typeof gettext === 'function'
      ? gettext('Search rubrics...')
      : 'Поиск по рубрикам…';

    return (
      <aside className="dm-sidebar" aria-label={typeof gettext === 'function' ? gettext('Rubricator') : 'Рубрикатор'}>
        {hasTerms && (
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
                  title={typeof gettext === 'function' ? gettext('Reset') : 'Очистить'}
                  aria-label={typeof gettext === 'function' ? gettext('Reset') : 'Очистить'}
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
  };
}


function mapDispatch(dispatch) {
  return {
    actions: bindActionCreators(Actions, dispatch),
    dispatch,
  };
}


export default connect(mapState, mapDispatch)(TermsTree);
