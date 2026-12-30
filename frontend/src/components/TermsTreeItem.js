import React, { PureComponent } from 'react';
import * as consts from '../constants/TermsTree';
import TermsTreeItemInfo from './TermsTreeItemInfo';
import tr from '../utils/i18n';


const TRIANGLE_SVG = (
  <svg className="dm-tri-icon" width="10" height="10" viewBox="0 0 12 12" aria-hidden="true">
    <path d="M2.6 4.2L6 7.8L9.4 4.2" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

const CLEAR_X_SVG = (
  <svg className="dm-clear-icon" width="10" height="10" viewBox="0 0 12 12" aria-hidden="true">
    <path d="M3.2 3.2L8.8 8.8M8.8 3.2L3.2 8.8" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" />
  </svg>
);


const CALENDAR_SLUG_SET = new Set(consts.CALENDAR_TERM_SLUGS || ['added-year', 'added-month', 'added-day']);

function isHiddenInTree(node, hideCalendarTerms = false) {
  if (!node)
    return true;
  if (hideCalendarTerms && CALENDAR_SLUG_SET.has(String(node.slug || '')))
    return true;
  if (!node.view_class)
    return false;
  return String(node.view_class).split(/\s+/).includes('hide-in-tree');
}


function nodeMatchesQuery(node, qFold, hideCalendarTerms = false) {
  if (!qFold)
    return true;
  if (isHiddenInTree(node, hideCalendarTerms))
    return false;
  const name = (node.name || '').toLowerCase();
  const slug = (node.slug || '').toLowerCase();
  if (node.isVisible && node.isVisible() && (name.includes(qFold) || slug.includes(qFold)))
    return true;
  return Array.isArray(node.children) && node.children.some((ch) => nodeMatchesQuery(ch, qFold, hideCalendarTerms));
}


function hasRenderableNode(node, qFold, hideCalendarTerms = false) {
  if (!node || isHiddenInTree(node, hideCalendarTerms))
    return false;
  if (qFold && !nodeMatchesQuery(node, qFold, hideCalendarTerms))
    return false;
  if (node.isVisible && node.isVisible())
    return true;
  return Array.isArray(node.children) && node.children.some((ch) => hasRenderableNode(ch, qFold, hideCalendarTerms));
}


function hasPositiveTagInSubtree(node, tagged) {
  if (!node || !tagged)
    return false;
  if (node.id != null && Boolean(tagged[node.id]))
    return true;
  return Array.isArray(node.children) && node.children.some((ch) => hasPositiveTagInSubtree(ch, tagged));
}


function hasPositiveDescendant(node, tagged) {
  if (!node || !tagged)
    return false;
  if (Array.isArray(node.children) && node.children.length > 0)
    return node.children.some((ch) => hasPositiveTagInSubtree(ch, tagged));
  return Boolean(tagged.hasTaggedDescendant && tagged.hasTaggedDescendant(node));
}


function hasExcludedInSubtree(node, tagged) {
  if (!node || !tagged)
    return false;
  if (node.id != null && Boolean(tagged.excluded && tagged.excluded[node.id]))
    return true;
  return Array.isArray(node.children) && node.children.some((ch) => hasExcludedInSubtree(ch, tagged));
}


function isNodeImplicitlyIncluded(node, tagged) {
  if (!node || !tagged || (node.isLimbOrAnd && node.isLimbOrAnd()))
    return false;
  const isTagged = node.id != null && Boolean(tagged[node.id]);
  const isExcluded = Boolean(tagged.excluded && tagged.excluded[node.id]);
  const isInheritedExcluded = !isExcluded && Boolean(
    tagged.isExcludedOrAncestorExcluded && tagged.isExcludedOrAncestorExcluded(node)
  );
  if (isTagged || isExcluded || isInheritedExcluded || hasPositiveDescendant(node, tagged))
    return false;

  const parent = node.parent;
  if (!parent)
    return false;

  const parentRule = parent.semantic_rule || consts.SEMANTIC_RULE_AND;
  const parentKids = Array.isArray(parent.children) ? parent.children : [];
  const parentIsLimb = Boolean(parent.isLimbOrAnd && parent.isLimbOrAnd());

  if (parentRule === consts.SEMANTIC_RULE_XOR) {
    const hasPositiveSibling = parentKids.some((ch) => hasPositiveTagInSubtree(ch, tagged));
    if (hasPositiveSibling)
      return false;
    const hasExcludedSibling = !hasExcludedInSubtree(node, tagged) && parentKids.some((ch) => hasExcludedInSubtree(ch, tagged));
    if (hasExcludedSibling)
      return true;
    if (parentIsLimb)
      return false;
    const parentEffectiveChecked = parent.id != null && Boolean(tagged[parent.id]) && !hasPositiveDescendant(parent, tagged);
    return parentEffectiveChecked || isNodeImplicitlyIncluded(parent, tagged);
  }

  if (parentRule === consts.SEMANTIC_RULE_OR) {
    if (parentIsLimb)
      return false;
    const parentEffectiveChecked = parent.id != null && Boolean(tagged[parent.id]) && !hasPositiveDescendant(parent, tagged);
    return parentEffectiveChecked || isNodeImplicitlyIncluded(parent, tagged);
  }

  return false;
}


export default class TermsTreeItem extends PureComponent {
  handleItemClick = (e) => {
    const { term, actions } = this.props;
    e.preventDefault();
    e.stopPropagation();
    if (e.altKey && actions.toggleExcludeTerm && !term.isLimbOrAnd()) {
      actions.toggleExcludeTerm(term);
      return;
    }
    actions.toggleTerm(term);
  };

  handleExpandClick = (e) => {
    const { term, actions } = this.props;
    e.preventDefault();
    e.stopPropagation();
    if (actions.toggleExpandTerm) {
      actions.toggleExpandTerm(term);
    } else {
      actions.toggleTerm(term);
    }
  };

  handleExcludeClick = (e) => {
    const { term, actions } = this.props;
    e.preventDefault();
    e.stopPropagation();
    if (actions.toggleExcludeTerm) {
      actions.toggleExcludeTerm(term);
    }
  };

  handleResetTermClick = (e) => {
    const { term, actions } = this.props;
    e.preventDefault();
    e.stopPropagation();
    actions.resetTerm(term);
  };

  handleResetBranchClick = (e) => {
    const { term, actions } = this.props;
    e.preventDefault();
    e.stopPropagation();
    actions.resetBranch(term);
  };

  renderChildrenList() {
    const {
      term,
      details,
      actions,
      tagged,
      expanded,
      infoExpanded,
      realPotential,
      filterQuery,
      hideCalendarTerms = false,
    } = this.props;
    const qFold = String(filterQuery || '').trim().toLowerCase();
    return term.children
      .filter((child) => hasRenderableNode(child, qFold, hideCalendarTerms))
      .map((child) => (
        <TermsTreeItem
          key={child.id}
          term={child}
          details={details}
          tagged={tagged}
          expanded={expanded}
          infoExpanded={infoExpanded}
          realPotential={realPotential}
          filterQuery={filterQuery}
          hideCalendarTerms={hideCalendarTerms}
          actions={actions}
        />
      ));
  }

  render() {
    const {
      term,
      details,
      actions,
      tagged,
      expanded,
      infoExpanded,
      realPotential,
      filterQuery = '',
      hideCalendarTerms = false,
    } = this.props;
    const { children, parent } = term;
    const qFold = String(filterQuery || '').trim().toLowerCase();

    const isVisible = term.isVisible();
    if (!isVisible) {
      if (qFold && !nodeMatchesQuery(term, qFold, hideCalendarTerms))
        return null;
      const childItems = this.renderChildrenList();
      if (!childItems.length)
        return null;
      return <li className="ex-empty"><ul>{childItems}</ul></li>;
    }

    if (isHiddenInTree(term, hideCalendarTerms))
      return null;

    if (qFold && !nodeMatchesQuery(term, qFold, hideCalendarTerms))
      return null;

    let reset_icon = null,
      reset_item = null,
      info = null,
      semantic_class = '',
      state_class = '';

    const is_limb_or_and = term.isLimbOrAnd(),
      is_tagged = Boolean(tagged[term.id]),
      is_excluded = Boolean(tagged.excluded && tagged.excluded[term.id]),
      is_inherited_excluded = !is_excluded && Boolean(
        tagged.isExcludedOrAncestorExcluded && tagged.isExcludedOrAncestorExcluded(term)
      ),
      is_expanded = Boolean(expanded[term.id]),
      force_open = Boolean(qFold && children.some((ch) => nodeMatchesQuery(ch, qFold))),
      show_children = (force_open || (!is_limb_or_and && is_tagged) || is_expanded) && !term.is_leaf;

    const rule = (parent && parent.semantic_rule) || consts.SEMANTIC_RULE_AND;
    const siblings = term.siblings;

    if (is_limb_or_and) {
      semantic_class = 'ex-and';
    } else if (rule === consts.SEMANTIC_RULE_OR) {
      semantic_class = 'ex-or';
    } else if (rule === consts.SEMANTIC_RULE_XOR) {
      semantic_class = 'ex-xor';
    }

    if ((!is_limb_or_and && is_tagged) || (is_limb_or_and && (is_expanded || force_open)))
      state_class = 'ex-on';
    else
      state_class = 'ex-off';

    if (
      rule !== consts.SEMANTIC_RULE_AND &&
      tagged[term.id] !== true &&
      !is_excluded &&
      tagged.isAnyTagged(siblings)
    ) {
      state_class = 'ex-other';
    }

    if (term.short_description) {
      info = (
        <TermsTreeItemInfo
          term={term}
          isOpen={Boolean(infoExpanded[term.id])}
          detail={details[term.id]}
          actions={actions}
        />
      );
    }

    if (term.semantic_rule === consts.SEMANTIC_RULE_XOR && show_children && !qFold) {
      const any_tagged = tagged.isAnyTagged(children);
      const reset_class = any_tagged ? 'ex-xor ex-off' : 'ex-xor ex-on';

      reset_item = (
        <li className={`${reset_class} dm-facet-item`}>
          <div className={`dm-facet-row is-xor-item${any_tagged ? '' : ' is-checked'}`}>
            <span className="dm-branch-spacer" aria-hidden="true" />
            <button
              type="button"
              role="radio"
              aria-checked={any_tagged ? 'false' : 'true'}
              className="dm-facet-label ex-label"
              onClick={this.handleResetTermClick}
            >
              <span className="dm-control is-radio" aria-hidden="true">
                <i className="ex-icon-slug" />
              </span>
              <span className="dm-facet-text">{tr('All')}</span>
            </button>
          </div>
        </li>
      );
    }

    if (
      children.length &&
      !tagged.isAncestorTagged(term) &&
      tagged.isAnyTagged(children) &&
      term.structure === consts.STRUCTURE_LIMB
    ) {
      reset_icon = (
        <button
          type="button"
          onClick={this.handleResetBranchClick}
          className="dm-facet-clear ex-icon-reset"
          title={tr('Reset section filter')}
          aria-label={tr('Reset section filter')}
        >
          {CLEAR_X_SVG}
        </button>
      );
    }

    let li_classname = `${semantic_class} ${state_class} `;
    let isDimmed = false;
    if (realPotential.has_metadata && !realPotential.rils[term.id] && !is_tagged && !is_excluded) {
      if (!realPotential.pots[term.id]) {
        li_classname += 'ex-no-potential ';
        isDimmed = true;
      } else {
        li_classname += 'ex-no-real ';
      }
    }

    // 1. Top-level GoGen facet group header (Limb / AND container)
    if (is_limb_or_and) {
      const render_children = show_children
        ? <ul className="dm-facet-list">{reset_item}{this.renderChildrenList()}</ul>
        : null;

      return (
        <li
          className={`${li_classname}dm-facet-group${show_children ? '' : ' is-collapsed'}`}
          data-structure={term.structure}
          data-view-class={term.view_class}
          data-slug={term.slug}
        >
          <div className="dm-facet-head-row">
            <button
              type="button"
              className="dm-facet-head ex-label"
              onClick={this.handleItemClick}
              aria-expanded={show_children ? 'true' : 'false'}
            >
              <span className="dm-caret" aria-hidden="true">{TRIANGLE_SVG}</span>
              <span className="dm-facet-head-text">{term.name}</span>
            </button>
            {info}
            {reset_icon}
          </div>
          {render_children}
        </li>
      );
    }

    // 2. Selectable GoGen facet row (4-state hierarchical checkbox / XOR radio + [−] exclude)
    const isXor = rule === consts.SEMANTIC_RULE_XOR;
    const hasPosDesc = hasPositiveDescendant(term, tagged);
    const isAncestorPath = !is_excluded && !is_inherited_excluded && hasPosDesc;
    const isEffectiveChecked = is_tagged && !is_excluded && !is_inherited_excluded && !isAncestorPath;
    const isDescendantIncluded = isNodeImplicitlyIncluded(term, tagged);
    const hasExpandableKids = !term.is_leaf && Array.isArray(children) && children.length > 0;

    let rowRoleCls = '';
    if (is_excluded) {
      rowRoleCls = ' is-excluded';
    } else if (is_inherited_excluded) {
      rowRoleCls = ' is-inherited-excluded';
    } else if (isEffectiveChecked) {
      rowRoleCls = ' is-checked';
    } else if (isAncestorPath) {
      rowRoleCls = ' is-ancestor-path';
    } else if (isDescendantIncluded) {
      rowRoleCls = ' is-descendant-included';
    }

    const render_children = show_children
      ? <ul className="dm-facet-sublist">{reset_item}{this.renderChildrenList()}</ul>
      : null;

    const isInfoOpen = Boolean(infoExpanded && infoExpanded[term.id]);

    return (
      <li
        className={`${li_classname}dm-facet-item`}
        data-structure={term.structure}
        data-view-class={term.view_class}
        data-slug={term.slug}
      >
        <div className={`dm-facet-row${isXor ? ' is-xor-item' : ''}${rowRoleCls}${isDimmed ? ' is-dimmed' : ''}${isInfoOpen ? ' is-info-open' : ''}`}>
          {hasExpandableKids ? (
            <button
              type="button"
              className={`dm-branch-toggle${show_children ? '' : ' is-closed'}`}
              onClick={this.handleExpandClick}
              aria-label={show_children ? tr('Collapse branch') : tr('Expand branch')}
            >
              {TRIANGLE_SVG}
            </button>
          ) : (
            <span className="dm-branch-spacer" aria-hidden="true" />
          )}

          <button
            type="button"
            role={isXor ? 'radio' : 'checkbox'}
            aria-checked={
              !isXor && (is_excluded || is_inherited_excluded || isAncestorPath)
                ? 'mixed'
                : (isEffectiveChecked ? 'true' : 'false')
            }
            className="dm-facet-label ex-label"
            onClick={this.handleItemClick}
            title={
              is_excluded
                ? tr('Excluded — click to remove exclusion')
                : tr('Alt + click or [−] — exclude from selection')
            }
          >
            <span className={`dm-control ${isXor ? 'is-radio' : 'is-checkbox'}`} aria-hidden="true">
              <i className="ex-icon-slug" />
            </span>
            <span className="dm-facet-text">{term.name}</span>
          </button>

          {info}

          {!is_excluded && !is_inherited_excluded && (
            <button
              type="button"
              className="dm-facet-excl-btn"
              onClick={this.handleExcludeClick}
              title={tr('Exclude from selection (Alt + click)')}
              aria-label={`${tr('Exclude')}: ${term.name}`}
            >
              −
            </button>
          )}
        </div>
        {render_children}
      </li>
    );
  }
}
