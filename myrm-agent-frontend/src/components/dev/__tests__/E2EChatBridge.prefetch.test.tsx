/**
 * The chat bridge starts loading the send pipeline as soon as it mounts, so the first send of a page does not start
 * the wait for the lazily loaded request layer from zero.
 *
 * Real scenario: a cold dev page waits about 15 s for that layer the first time anything asks for it. A refactor
 * that drops the call, or lets it run on a host that is not a local dev host, changes how long every first send
 * takes without a type error. The bridge members, the SSE recorder and the loader are doubles; the host guard is real.
 * The loader is a plain function, not a spy: a spy keeps a handler on the promise it returns, which would hide an
 * unhandled rejection.
 */
import { render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const loader = vi.hoisted(() => {
  const state = { calls: 0, load: (): Promise<unknown> => Promise.resolve({}) };
  return {
    state,
    loadMessageRequest: () => {
      state.calls += 1;
      return state.load();
    },
  };
});
vi.mock('@/store/chat/messageRequestLoader', () => ({ loadMessageRequest: loader.loadMessageRequest }));
vi.mock('@/components/dev/e2eBridge/members/createE2eChatBridge', () => ({ createE2eChatBridge: () => ({}) }));
vi.mock('@/components/dev/e2eBridge/sseCapture', () => ({
  createSseCapture: () => ({ record: () => undefined, members: {} }),
}));

import E2EChatBridge from '@/components/dev/E2EChatBridge';

const originalLocation = window.location;

function setHostname(hostname: string): void {
  Object.defineProperty(window, 'location', { configurable: true, value: { hostname } });
}

beforeEach(() => {
  loader.state.calls = 0;
  loader.state.load = () => Promise.resolve({});
});

afterEach(() => {
  Object.defineProperty(window, 'location', { configurable: true, value: originalLocation });
});

describe('E2EChatBridge prefetch', () => {
  it.each(['127.0.0.1', 'localhost'])('starts loading the send pipeline when it mounts on %s', (host) => {
    setHostname(host);
    render(<E2EChatBridge />);

    expect(loader.state.calls).toBe(1);
  });

  it('loads nothing on a host that is not a local dev host', () => {
    setHostname('example.com');
    render(<E2EChatBridge />);

    expect(loader.state.calls).toBe(0);
  });

  it('leaves a failed load to the send, which waits for the layer itself', async () => {
    setHostname('localhost');
    loader.state.load = () => Promise.reject(new Error('Loading chunk 1_iz failed'));
    const unhandled: unknown[] = [];
    const record = (reason: unknown) => unhandled.push(reason);
    process.on('unhandledRejection', record);
    try {
      render(<E2EChatBridge />);
      await new Promise((resolve) => setTimeout(resolve, 20));

      expect(loader.state.calls).toBe(1);
      expect(unhandled).toEqual([]);
    } finally {
      process.off('unhandledRejection', record);
    }
  });
});
