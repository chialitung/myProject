/* Shared overlay motion and accessible confirmation without changing business state. */
(() => {
  'use strict';
  let confirmSeq = 0;
  const reducedMotion = () => Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);

  function afterTransition(el, done, {duration = 180, property} = {}) {
    let finished = false;
    const finish = event => {
      if (finished || (event && (event.target !== el || (property && event.propertyName !== property)))) return;
      finished = true;
      el.removeEventListener('transitionend', finish);
      clearTimeout(timer);
      done();
    };
    const timer = setTimeout(() => finish(), reducedMotion() ? 0 : duration + 60);
    el.addEventListener('transitionend', finish);
    return () => {
      finished = true;
      el.removeEventListener('transitionend', finish);
      clearTimeout(timer);
    };
  }

  function cancelPanelHide(panel) {
    panel._uiCancelHide?.();
    panel._uiCancelHide = null;
    panel.classList.remove('is-exiting');
  }

  function showPanel(panel) {
    cancelPanelHide(panel);
    panel.hidden = false;
  }

  function hidePanel(panel) {
    cancelPanelHide(panel);
    if (panel.hidden) return;
    if (reducedMotion()) {
      panel.hidden = true;
      return;
    }
    panel.classList.add('is-exiting');
    let finished = false;
    const finish = event => {
      if (finished || (event && event.target !== panel)) return;
      finished = true;
      panel.removeEventListener('animationend', finish);
      clearTimeout(timer);
      panel._uiCancelHide = null;
      panel.classList.remove('is-exiting');
      panel.hidden = true;
    };
    const timer = setTimeout(finish, 220);
    panel.addEventListener('animationend', finish);
    panel._uiCancelHide = () => {
      finished = true;
      panel.removeEventListener('animationend', finish);
      clearTimeout(timer);
    };
  }

  function confirm({
    title, message, confirmText = '确认', cancelText = '取消',
    danger = false, className = 'mp-confirm', parent = document.body
  }) {
    return new Promise(resolve => {
      const active = document.activeElement;
      const opener = active && active !== document.body ? active : null;
      const id = 'ui-confirm-' + (++confirmSeq);
      const dialog = document.createElement('dialog');
      dialog.className = className;
      dialog.setAttribute('aria-labelledby', id + '-title');
      dialog.setAttribute('aria-describedby', id + '-desc');
      const form = document.createElement('form');
      form.method = 'dialog';
      const heading = document.createElement('h3');
      heading.id = id + '-title';
      heading.textContent = title;
      const body = document.createElement('p');
      body.id = id + '-desc';
      body.textContent = message;
      const controls = document.createElement('div');
      controls.className = 'controls';
      const cancel = document.createElement('button');
      cancel.type = 'submit';
      cancel.className = 'btn';
      cancel.value = 'cancel';
      cancel.dataset.cancel = '';
      cancel.autofocus = true;
      cancel.textContent = cancelText;
      const accept = document.createElement('button');
      accept.type = 'submit';
      accept.className = 'btn ' + (danger ? 'danger' : 'primary');
      accept.value = 'ok';
      accept.dataset.accept = '';
      accept.textContent = confirmText;
      controls.append(cancel, accept);
      form.append(heading, body, controls);
      dialog.append(form);
      dialog.onclose = () => {
        const ok = dialog.returnValue === 'ok';
        dialog.remove();
        requestAnimationFrame(() => {
          if (document.activeElement !== document.body) return;
          const target = opener?.isConnected && !opener.closest('[inert]') ? opener
            : document.querySelector('dialog.mp-drawer[open] [data-heading],dialog.mp-drawer[open] input:not([type=hidden]),dialog.mp-drawer[open] button,#db-health[open] h3');
          if (target?.isConnected && !target.closest('[inert]')) target.focus({preventScroll:true});
        });
        resolve(ok);
      };
      parent.append(dialog);
      dialog.showModal();
    });
  }

  globalThis.BoardOverlay = Object.freeze({reducedMotion, afterTransition, showPanel, hidePanel, confirm});
})();
