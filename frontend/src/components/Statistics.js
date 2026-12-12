import React from 'react';
import { useSelector } from 'react-redux';


const Statistics = React.memo(function Statistics() {
  const total = useSelector((state) => state.entities?.items?.meta?.count);
  const offset = useSelector((state) => state.entities?.items?.meta?.offset);
  const limit = useSelector((state) => state.entities?.items?.meta?.limit);

  if (!total)
    return <span/>;

  const start = (offset || 0) + 1;
  const to = Math.min(total, (offset || 0) + (limit || 0));

  return (
    <span>{start} - {to} {gettext('from')} {total}</span>
  );
});

export default Statistics;
