import React from 'react';


const NoDataTemplate = React.memo(function NoDataTemplate() {
  return (
    <div className="ex-no-data">
      <div className="ex-no-data__content">
        <div className="ex-no-data__icon-wrapper">
          <div className="ex-no-data__icon" />
        </div>
        <div className="ex-no-data__message-wrapper">
          <div className="ex-no-data__message" />
        </div>
      </div>
    </div>
  );
});

export default NoDataTemplate;
