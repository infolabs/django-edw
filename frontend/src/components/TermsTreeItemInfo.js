import React, { useCallback, useEffect } from 'react';
import tr from '../utils/i18n';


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

  const wrapRef = React.useRef(null);

  useEffect(() => {
    if (!expanded) return undefined;
    const onDocDown = (ev) => {
      if (wrapRef.current && !wrapRef.current.contains(ev.target)) {
        actions.hideInfo(term);
      }
    };
    const onKey = (ev) => {
      if (ev.key === 'Escape') {
        actions.hideInfo(term);
      }
    };
    document.addEventListener('mousedown', onDocDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [expanded, term, actions]);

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
    <span ref={wrapRef} className="ex-description-wrapper dm-info-wrap">
      <button
        type="button"
        className={`dm-term-info-btn${expanded ? ' is-active' : ''}`}
        title={term.short_description || term.name}
        aria-label={`${tr('Term description')}: ${term.name}`}
        aria-expanded={expanded ? 'true' : 'false'}
        onClick={handleIconClick}
      >
        <i className="ex-icon-info" aria-hidden="true">i</i>
      </button>
      <div className={expanded ? 'ex-baloon dm-info-popover ex-baloon-show' : 'ex-baloon dm-info-popover ex-baloon-hide'}>
        <div className="ex-arrow" />
        <div className="dm-info-popover-head">
          <span className="dm-info-popover-title">{term.name}</span>
          <button
            type="button"
            className="ex-close dm-info-popover-close"
            onClick={handleCloseClick}
            aria-label={tr('Close')}
          >
            ×
          </button>
        </div>
        <div className="dm-info-popover-body">{description}</div>
      </div>
    </span>
  );
});

export default TermsTreeItemInfo;
