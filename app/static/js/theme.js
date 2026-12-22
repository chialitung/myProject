/* Intentionally synchronous in <head>: select the palette before the first paint.
   Stored separately from draft/display preferences; only a preset ID is accepted. */
(() => {
  'use strict';
  const key = 'tm-board-theme-v1';
  const read = () => {
    try { return localStorage.getItem(key) === 'cranberry' ? 'cranberry' : 'default'; }
    catch { return 'default'; }
  };
  let current;
  function apply(theme, persisted) {
    current = theme;
    document.documentElement.dataset.theme = theme;
    window.dispatchEvent(new CustomEvent('boardthemechange', {detail:{theme, persisted}}));
    return {theme, persisted};
  }
  function set(theme) {
    if (theme !== 'default' && theme !== 'cranberry') throw new TypeError('不支持的主题色');
    let persisted = true;
    try {
      if (theme === 'default') localStorage.removeItem(key);
      else localStorage.setItem(key, theme);
    } catch { persisted = false; }
    return apply(theme, persisted);
  }
  function synchronize() {
    const theme = read();
    if (current !== theme) apply(theme, true);
  }
  globalThis.BoardTheme = Object.freeze({get:() => current, set, reset:() => set('default')});
  window.addEventListener('storage', event => {
    // Read latest state, not stale event.newValue from a burst of tab changes.
    if (event.key === key || event.key === null) synchronize();
  });
  window.addEventListener('pageshow', event => {
    if (event.persisted) synchronize();
  });
  synchronize();
})();

// Bind all requests in one document to the database that supplied its first response.
(() => {
  let environment;
  const root = document.documentElement;
  function changed() {
    if (document.getElementById('environment-warning')) return;
    const warning = document.createElement('div');
    warning.id = 'environment-warning';
    warning.setAttribute('role', 'alert');
    warning.textContent = '环境已切换。请保留未保存的内容，然后刷新页面。';
    document.body.prepend(warning);
  }
  globalThis.BoardFetch = async (url, options={}) => {
    const headers = new Headers(options.headers);
    if (environment) headers.set('X-Board-Environment', environment);
    const response = await fetch(url, {...options, headers});
    const actual = response.headers.get('X-Board-Environment');
    if (!actual) return response;
    if (environment && environment !== actual) {
      changed();
      throw new Error('环境已切换，请保留草稿并刷新。');
    }
    if (!environment) {
      environment = actual;
      root.dataset.environment = actual;
      document.querySelectorAll('#environment-switch button').forEach(button => {
        button.setAttribute('aria-pressed',String(button.dataset.environment === actual));
        button.disabled = false;
      });
    }
    return response;
  };
  window.addEventListener('storage', event => {
    if (event.key === 'tm-board-environment' && environment && event.newValue !== environment) changed();
  });
})();
