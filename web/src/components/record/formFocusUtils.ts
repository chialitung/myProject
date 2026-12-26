function isVisible(el: HTMLElement): boolean {
  if (el.hasAttribute('hidden') || el.closest('[hidden], [inert], [aria-hidden="true"]')) return false;
  if (typeof window === 'undefined' || typeof window.getComputedStyle !== 'function') return true;
  for (let node: HTMLElement | null = el; node; node = node.parentElement) {
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
  }
  return true;
}

export function findFirstInvalidControl(scope: ParentNode | null | undefined): HTMLElement | null {
  if (!scope) return null;
  for (const el of Array.from(scope.querySelectorAll<HTMLElement>('[aria-invalid="true"]'))) {
    if (el.getAttribute('type') === 'hidden') continue;
    if ('disabled' in el && Boolean((el as HTMLInputElement).disabled)) continue;
    if (isVisible(el)) return el;
  }
  return null;
}

function findScrollParent(el: HTMLElement): HTMLElement | null {
  for (let node = el.parentElement; node; node = node.parentElement) {
    if (typeof window === 'undefined' || typeof window.getComputedStyle !== 'function') return null;
    const { overflowY } = window.getComputedStyle(node);
    if (/(auto|scroll|overlay)/.test(overflowY)) return node;
  }
  return null;
}

export function revealAndFocusField(el: HTMLElement | null, boundary?: HTMLElement | null): void {
  if (!el || typeof el.focus !== 'function') return;
  el.focus({ preventScroll: true });
  const scroller = findScrollParent(el);
  if (!scroller || typeof window === 'undefined' || typeof window.getComputedStyle !== 'function') {
    el.scrollIntoView?.({ block: 'center' });
    return;
  }
  const panel = boundary?.closest<HTMLElement>('.ui-drawer-panel, .ui-dialog-panel, .board-create-drawer, .req-v1-drawer')
    ?? el.closest<HTMLElement>('.ui-drawer-panel, .ui-dialog-panel, .board-create-drawer, .req-v1-drawer');
  const sr = scroller.getBoundingClientRect();
  const header = panel?.querySelector<HTMLElement>('.ui-drawer-header') ?? null;
  const footer = panel?.querySelector<HTMLElement>('.ui-drawer-footer') ?? null;
  const topBound = Math.max(sr.top, header?.getBoundingClientRect().bottom ?? sr.top);
  const bottomBound = Math.min(sr.bottom, footer?.getBoundingClientRect().top ?? sr.bottom);
  const er = el.getBoundingClientRect();
  let delta = 0;
  if (er.top < topBound + 8) delta = er.top - topBound - 8;
  else if (er.bottom > bottomBound - 8) delta = er.bottom - bottomBound + 8;
  if (delta !== 0) scroller.scrollTop += delta;
}

export function getFocusableElements(container: HTMLElement | null | undefined): HTMLElement[] {
  if (!container) return [];
  return Array.from(container.querySelectorAll<HTMLElement>(
    'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"]), [contenteditable="true"]',
  )).filter((el) => isVisible(el) && !el.closest('[inert]'));
}
