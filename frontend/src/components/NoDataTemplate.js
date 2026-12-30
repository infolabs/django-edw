import React from 'react';
import tr from '../utils/i18n';


const NoDataTemplate = React.memo(function NoDataTemplate() {
  return (
    <div className="ex-no-data" role="status">
      <div className="ex-no-data__content">
        <div className="ex-no-data__icon-wrapper" aria-hidden="true">
          <div className="ex-no-data__icon" />
        </div>
        <div className="ex-no-data__message-wrapper">
          <div className="ex-no-data__message">{tr('No data to display')}</div>
        </div>
      </div>
    </div>
  );
});

export default NoDataTemplate;
