/* Display preferences only. No credentials, project content, or server writes. */
(() => {
  const key = 'tm-board-preferences-v1';
  const options = Object.freeze({
    workScope: ['all','late','week','next'],
    agendaOrder: ['new','due'],
    reportSource: ['auto','sqlite','project_json']
  });
  const normalize = source => Object.fromEntries(Object.entries(options)
    .map(([name, allowed])=>[name,allowed.includes(source?.[name]) ? source[name] : allowed[0]]));
  function get() {
    try { return normalize(JSON.parse(localStorage.getItem(key))); }
    catch { return normalize(); }
  }
  globalThis.BoardPreferences = Object.freeze({
    get,
    set(values) {
      const selected = normalize(values);
      localStorage.setItem(key, JSON.stringify(selected));
      return selected;
    },
    reset() {
      localStorage.removeItem(key);
      return normalize();
    }
  });
})();
