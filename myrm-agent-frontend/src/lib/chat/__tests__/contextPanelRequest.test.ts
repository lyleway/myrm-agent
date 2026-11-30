import { describe, expect, it, vi } from 'vitest';

import { onContextPanelRequest, requestContextPanel } from '../contextPanelRequest';

describe('contextPanelRequest', () => {
  it('reports the request as unanswered while no panel is registered', () => {
    expect(requestContextPanel()).toBe(false);
  });

  it('opens the registered panel and reports the request as answered', () => {
    const open = vi.fn();
    const unregister = onContextPanelRequest(open);

    expect(requestContextPanel()).toBe(true);
    expect(open).toHaveBeenCalledOnce();

    unregister();
  });

  it('reports the request as unanswered where there is no window to dispatch on', () => {
    vi.stubGlobal('window', undefined);
    try {
      expect(requestContextPanel()).toBe(false);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('is unanswered again once the panel unregisters', () => {
    const open = vi.fn();
    onContextPanelRequest(open)();

    expect(requestContextPanel()).toBe(false);
    expect(open).not.toHaveBeenCalled();
  });
});
