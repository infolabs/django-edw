import React from 'react';
import { useSelector } from 'react-redux';


const Statistics = React.memo(function Statistics() {
  const total = useSelector((state) => state.entities?.items?.meta?.count);
  const offset = useSelector((state) => state.entities?.items?.meta?.offset);
  const limit = useSelector((state) => state.entities?.items?.meta?.limit);
  const loading = useSelector((state) => Boolean(state.entities?.items?.loading));

  if (!total) {
    if (loading) {
      return (
        <span className="ex-statistic-loading" role="status" aria-live="polite">
          <span className="ex-spinner" aria-hidden="true" />
          <span>{typeof gettext === 'function' ? gettext('Loading...') : 'Loading...'}</span>
        </span>
      );
    }
    return <span/>;
  }

  const start = (offset || 0) + 1;
  const to = Math.min(total, (offset || 0) + (limit || 0));

  return (
    <span>
      {loading && <span className="ex-spinner" aria-hidden="true" style={{ marginRight: 6 }} />}
      {start} - {to} {gettext('from')} {total}
    </span>
  );
});

export default Statistics;
