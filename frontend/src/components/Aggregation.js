import React from 'react';
import { useSelector } from 'react-redux';


const Aggregation = React.memo(function Aggregation() {
  const aggregation = useSelector((state) => state.entities?.items?.meta?.aggregation);

  if (!aggregation || typeof aggregation !== 'object')
    return <span/>;

  const validKeys = Object.keys(aggregation).filter(
    (k) => aggregation[k] && aggregation[k].name != null && aggregation[k].value != null
  );

  if (!validKeys.length)
    return <span/>;

  return (
    <ul className="ex-aggregation-attrs">
      {validKeys.map((k) => (
        <li key={k} data-slug={k}>
          <strong>{aggregation[k].name}:</strong>&nbsp;
          {aggregation[k].value}
        </li>
      ))}
    </ul>
  );
});

export default Aggregation;
