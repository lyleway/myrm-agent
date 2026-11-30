"""Page-side scripts the snapshot runs next to the browser's own ARIA text.

[INPUT]
- none (imports no other project module)

[OUTPUT]
- MODAL_BLOCKING_SCRIPT: finds the open layer (dialog or overlay) that really covers the page, with a selector for it
- HOVER_SURFACE_SCRIPT: finds triggers whose sub-menus appear on hover

[POS]
Browser-side JavaScript constants. They read the page and never change it. The blocking-layer script names a layer
only when it is drawn and either declares itself modal or hides most of the controls outside it; which controls the
layer covers is decided from the browser's element references, not from anything this script returns.
"""

MODAL_BLOCKING_SCRIPT = """
(function() {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const vpArea = vw * vh;
  if (vpArea <= 0) return null;

  const root = document.documentElement;
  const body = document.body;
  const CONTROLS = 'a[href], button, input:not([type="hidden"]), select, textarea, summary, ' +
    '[role="button"], [role="link"], [role="checkbox"], [role="tab"], [role="menuitem"], ' +
    '[tabindex]:not([tabindex="-1"])';
  const MAX_SCANNED_CONTROLS = 5000;
  const MAX_TESTED_CONTROLS = 60;
  // An overlay that does not declare itself modal blocks the page only when it hides this share of the drawn
  // controls outside it; a container that merely overlaps one stray control (a skip link) is not a layer.
  const BLOCKING_SHARE = 0.5;

  // The part of a rectangle that lies inside the viewport.
  const visibleRect = (rect) => {
    const left = Math.max(rect.left, 0);
    const top = Math.max(rect.top, 0);
    const w = Math.max(0, Math.min(rect.right, vw) - left);
    const h = Math.max(0, Math.min(rect.bottom, vh) - top);
    return { left, top, w, h };
  };

  // Drawn at all: no hidden or inert ancestor, not transparent, not display:none or visibility:hidden.
  const isDrawn = (el) => {
    if (el.closest('[aria-hidden="true"], [inert]')) return false;
    if (typeof el.checkVisibility !== 'function') return true;
    return el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
  };

  const hitCenter = (visible) => document.elementFromPoint(visible.left + visible.w / 2, visible.top + visible.h / 2);

  // The element declares that everything outside it is inert: aria-modal, or a <dialog> opened with showModal().
  const declaresModal = (el) => {
    if (el.getAttribute('aria-modal') === 'true') return true;
    try {
      return el.matches(':modal');
    } catch (e) {
      return false;
    }
  };

  // Every drawn control with a part inside the viewport, found once for all candidates.
  let drawnControls = null;
  const getDrawnControls = () => {
    if (drawnControls !== null) return drawnControls;
    drawnControls = [];
    let scanned = 0;
    for (const control of document.querySelectorAll(CONTROLS)) {
      if (++scanned > MAX_SCANNED_CONTROLS) break;
      const visible = visibleRect(control.getBoundingClientRect());
      if (visible.w * visible.h > 0 && isDrawn(control)) drawnControls.push({ control, visible });
    }
    return drawnControls;
  };

  const candidates = [];
  for (const el of document.querySelectorAll('*')) {
    if (el.tagName === 'SCRIPT' || el.tagName === 'STYLE') continue;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.pointerEvents === 'none') continue;

    const role = (el.getAttribute('role') || '').toLowerCase();
    const isModalAttr = el.getAttribute('aria-modal') === 'true';
    const isDialog = role === 'dialog' || role === 'alertdialog' || el.tagName === 'DIALOG';
    const visible = visibleRect(el.getBoundingClientRect());
    const coverage = (visible.w * visible.h) / vpArea;
    // The root and body fill the viewport in quirks mode (no doctype), so they are never a backdrop;
    // only an explicit modal attribute can make them one.
    const isRoot = el === root || el === body;
    if (!(isModalAttr || isDialog || (!isRoot && coverage >= 0.5))) continue;
    if (visible.w * visible.h <= 0 || !isDrawn(el)) continue;

    let zIndex = parseInt(style.zIndex, 10);
    if (isNaN(zIndex)) zIndex = 0;
    candidates.push({
      el, visible, coverage, zIndex,
      role: role || (isDialog ? 'dialog' : 'region'),
      isModal: isModalAttr || isDialog,
      declaredModal: declaresModal(el),
    });
  }
  if (candidates.length === 0) return null;

  candidates.sort((a, b) => {
    if (a.isModal !== b.isModal) return a.isModal ? -1 : 1;
    if (a.zIndex !== b.zIndex) return b.zIndex - a.zIndex;
    return b.coverage - a.coverage;
  });

  // A layer that declares itself modal is on top when the point at its visible center hits the layer itself. Any
  // other candidate (an overlay, or a dialog that leaves the page usable) is a layer only when it hides most of the
  // controls outside it: a page container holds its own controls and hides at most a stray one.
  const isOnTop = (c) => {
    if (c.declaredModal) {
      const hit = hitCenter(c.visible);
      return !!hit && c.el.contains(hit);
    }
    const outside = getDrawnControls().filter(({ control }) => !c.el.contains(control) && !control.contains(c.el));
    if (outside.length === 0) return false;
    const step = Math.ceil(outside.length / MAX_TESTED_CONTROLS);
    let tested = 0;
    let hidden = 0;
    for (let i = 0; i < outside.length; i += step) {
      tested++;
      const hit = hitCenter(outside[i].visible);
      if (hit && c.el.contains(hit)) hidden++;
    }
    return hidden >= tested * BLOCKING_SHARE;
  };

  // A selector that matches exactly this element, or null when none can be built (e.g. inside a shadow root).
  const selectorOf = (el) => {
    const unique = (selector) => {
      try {
        const found = document.querySelectorAll(selector);
        return found.length === 1 && found[0] === el;
      } catch (e) {
        return false;
      }
    };
    if (el.id && unique('#' + CSS.escape(el.id))) return '#' + CSS.escape(el.id);
    const parts = [];
    for (let node = el; node && node !== root; node = node.parentElement) {
      const parent = node.parentElement;
      if (!parent) return null;
      const sameTag = Array.from(parent.children).filter((child) => child.tagName === node.tagName);
      const tag = node.tagName.toLowerCase();
      parts.unshift(sameTag.length > 1 ? tag + ':nth-of-type(' + (sameTag.indexOf(node) + 1) + ')' : tag);
    }
    const selector = 'html > ' + parts.join(' > ');
    return unique(selector) ? selector : null;
  };

  for (const c of candidates) {
    if (!isOnTop(c)) continue;
    const selector = selectorOf(c.el);
    if (selector === null) continue;
    return {
      role: c.role,
      coverage: Math.round(c.coverage * 100) / 100,
      zIndex: c.zIndex,
      selector,
    };
  }
  return null;
})();
"""

HOVER_SURFACE_SCRIPT = """
(function() {
  const surfaces = [];
  const elements = document.querySelectorAll('button, [role="button"], a, [role="menuitem"], .dropdown, .menu-item');

  for (const el of elements) {
    if (surfaces.length >= 20) break;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') continue;

    // Check children or sibling dropdown menus that are currently hidden
    const container = el.parentElement || el;
    const subMenus = container.querySelectorAll('ul, [role="menu"], [role="listbox"], .dropdown-menu, .sub-menu');
    for (const sub of subMenus) {
      if (sub === el) continue;
      const subStyle = window.getComputedStyle(sub);
      const isHidden = subStyle.display === 'none' || subStyle.visibility === 'hidden' || subStyle.opacity === '0' || sub.offsetHeight === 0;

      if (isHidden) {
        // Collect prospective sub items
        const subItems = [];
        const items = sub.querySelectorAll('li, a, button, [role="menuitem"]');
        for (const it of items) {
          const txt = (it.innerText || it.getAttribute('aria-label') || '').trim();
          if (txt && txt.length < 50 && !subItems.includes(txt)) {
            subItems.push(txt);
            if (subItems.length >= 5) break;
          }
        }
        if (subItems.length > 0) {
          const triggerText = (el.innerText || el.getAttribute('aria-label') || '').trim();
          if (triggerText) {
            surfaces.push({
              triggerName: triggerText.substring(0, 50),
              triggerRole: (el.getAttribute('role') || el.tagName.toLowerCase()).substring(0, 20),
              subItems: subItems
            });
            break;
          }
        }
      }
    }
  }
  return surfaces;
})();
"""
