import React, { PureComponent } from 'react';
import * as consts from '../constants/TermsTree';
import TermsTreeItemInfo from './TermsTreeItemInfo';


export default class TermsTreeItem extends PureComponent {
  handleItemClick = (e) => {
    const { term, actions } = this.props;
    e.preventDefault();
    e.stopPropagation();
    actions.toggleTerm(term);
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
    const { term, details, actions, tagged, expanded, infoExpanded, realPotential } = this.props;
    return term.children.map((child) => (
      <TermsTreeItem
        key={child.id}
        term={child}
        details={details}
        tagged={tagged}
        expanded={expanded}
        infoExpanded={infoExpanded}
        realPotential={realPotential}
        actions={actions}
      />
    ));
  }

  render() {
    const { term, details, actions, tagged, expanded, infoExpanded, realPotential } = this.props;
    const { children, parent } = term;

    const isVisible = term.isVisible();
    if (!isVisible) {
      return <li className="ex-empty"><ul>{this.renderChildrenList()}</ul></li>;
    }

    let reset_icon = null,
      reset_item = null,
      info = null,
      semantic_class = '',
      state_class = '';

    const is_limb_or_and = term.isLimbOrAnd(),
      is_tagged = Boolean(tagged[term.id]),
      is_expanded = Boolean(expanded[term.id]),
      show_children = ((!is_limb_or_and && is_tagged) || is_expanded) && !term.is_leaf;

    const rule = (parent && parent.semantic_rule) || consts.SEMANTIC_RULE_AND;
    const siblings = term.siblings;

    if (is_limb_or_and) {
      semantic_class = 'ex-and';
    } else if (rule === consts.SEMANTIC_RULE_OR) {
      semantic_class = 'ex-or';
    } else if (rule === consts.SEMANTIC_RULE_XOR) {
      semantic_class = 'ex-xor';
    }

    if ((!is_limb_or_and && is_tagged) || (is_limb_or_and && is_expanded))
      state_class = 'ex-on';
    else
      state_class = 'ex-off';

    if (
      rule !== consts.SEMANTIC_RULE_AND &&
      tagged[term.id] !== true &&
      tagged.isAnyTagged(siblings)
    ) {
      state_class = 'ex-other';
    }

    const render_item = (
      <span className="ex-label" onClick={this.handleItemClick}>
        <i className="ex-icon-slug"/>
        {term.name}
      </span>
    );

    if (term.semantic_rule === consts.SEMANTIC_RULE_XOR && show_children) {
      const any_tagged = tagged.isAnyTagged(children);
      const reset_class = any_tagged ? 'ex-xor ex-off' : 'ex-xor ex-on';

      reset_item = (
        <li className={reset_class}>
          <span className="ex-label" onClick={this.handleResetTermClick}>
            <i className="ex-icon-slug"/>
            {gettext('All')}
          </span>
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
        <i
          onClick={this.handleResetBranchClick}
          className="ex-icon-reset"
        />
      );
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

    let li_classname = `${semantic_class} ${state_class} `;
    if (realPotential.has_metadata && !realPotential.rils[term.id])
      li_classname += !realPotential.pots[term.id] ? 'ex-no-potential ' : 'ex-no-real ';

    // Only allocate child React elements when the branch is actually expanded/shown.
    const render_children = show_children
      ? <ul>{reset_item}{this.renderChildrenList()}</ul>
      : null;

    return (
      <li
        className={li_classname}
        data-structure={term.structure}
        data-view-class={term.view_class}
        data-slug={term.slug}
      >
        {render_item}
        {info}
        {reset_icon}
        {render_children}
      </li>
    );
  }
}
