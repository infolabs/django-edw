import React, { useCallback, useEffect } from 'react';


const TermsTreeItemInfo = React.memo(function TermsTreeItemInfo({
  term,
  isOpen,
  infoExpanded,
  detail,
  details,
  actions,
}) {
  // Backward-compatible with callers passing either pre-sliced `isOpen`/`detail`
  // or full `infoExpanded`/`details` maps.
  const expanded = isOpen !== undefined ? isOpen : Boolean(infoExpanded && infoExpanded[term.id]);
  const loadedDetail = detail !== undefined ? detail : (details && details[term.id]);

  useEffect(() => {
    if (expanded && !loadedDetail && term.url) {
      actions.getTerm(term.url);
    }
  }, [expanded, loadedDetail, term.url, actions]);

  const handleIconClick = useCallback((e) => {
    e.preventDefault();
    e.stopPropagation();
    if (!expanded) {
      actions.showInfo(term);
      if (!loadedDetail && term.url)
        actions.getTerm(term.url);
    } else {
      actions.hideInfo(term);
    }
  }, [expanded, loadedDetail, term, actions]);

  const handleCloseClick = useCallback((e) => {
    e.preventDefault();
    e.stopPropagation();
    actions.hideInfo(term);
  }, [term, actions]);

  const description = expanded && loadedDetail && loadedDetail.description
    ? loadedDetail.description
    : term.short_description;

  return (
    <span className="ex-description-wrapper">
      <i
        className="ex-icon-info"
        title="Info"
        onClick={handleIconClick}
      />
      <div className={expanded ? 'ex-baloon ex-baloon-show' : 'ex-baloon ex-baloon-hide'}>
        <div className="ex-arrow"/>
        <button
          type="button"
          className="ex-close"
          onClick={handleCloseClick}
        >
          ×
        </button>
        <p>{description}</p>
      </div>
    </span>
  );
});

export default TermsTreeItemInfo;
