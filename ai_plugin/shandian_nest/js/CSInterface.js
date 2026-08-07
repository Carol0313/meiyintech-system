/**
 * 精简版 CSInterface（CEP）— 仅面板所需 API
 * 完整版可从 Adobe CEP 资源替换
 */
(function (global) {
  'use strict';

  function CSInterface() {}

  CSInterface.prototype.evalScript = function (script, callback) {
    if (callback === null || callback === undefined) {
      callback = function () {};
    }
    if (typeof window.__adobe_cep__ === 'undefined') {
      callback('{"ok":false,"error":"not_in_cep"}');
      return;
    }
    window.__adobe_cep__.evalScript(script, callback);
  };

  CSInterface.prototype.getSystemPath = function (pathType) {
    if (typeof window.__adobe_cep__ === 'undefined') return '';
    var path = decodeURI(window.__adobe_cep__.getSystemPath(pathType));
    return path;
  };

  CSInterface.prototype.getExtensionID = function () {
    if (typeof window.__adobe_cep__ === 'undefined') return '';
    return window.__adobe_cep__.getExtensionId();
  };

  CSInterface.prototype.openURLInDefaultBrowser = function (url) {
    if (typeof window.cep !== 'undefined' && window.cep.util) {
      cep.util.openURLInDefaultBrowser(url);
    }
  };

  global.SystemPath = {
    USER_DATA: 'userData',
    COMMON_FILES: 'commonFiles',
    MY_DOCUMENTS: 'myDocuments',
    APPLICATION: 'application',
    EXTENSION: 'extension',
    HOST_APPLICATION: 'hostApplication'
  };

  global.CSInterface = CSInterface;
})(window);
