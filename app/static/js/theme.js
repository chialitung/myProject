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
