import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import useBrowserRecordingStore from '../useBrowserRecordingStore';

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api')>();
  return { ...actual, getWsUrl: (path: string) => `ws://127.0.0.1:8080${path}` };
});

class MockWebSocket {
  static OPEN = 1;
  static instances: MockWebSocket[] = [];
  readyState = MockWebSocket.OPEN;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: (() => void) | null = null;
  send = vi.fn();
  close = vi.fn();

  constructor(readonly url: string) {
    MockWebSocket.instances.push(this);
  }

  /** A message of the server, as the browser delivers it. */
  receive(message: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
}

const state = () => useBrowserRecordingStore.getState();

const lastSocket = (): MockWebSocket => {
  const socket = MockWebSocket.instances.at(-1);
  if (!socket) {
    throw new Error('no recording connection was opened');
  }
  return socket;
};

describe('useBrowserRecordingStore when the server refuses the start', () => {
  beforeEach(() => {
    MockWebSocket.instances = [];
    vi.stubGlobal('WebSocket', MockWebSocket);
    state().reset();
  });

  afterEach(() => {
    state().reset();
    vi.unstubAllGlobals();
  });

  it('goes back to idle and shows the reason, since nothing is recording', () => {
    state().startRecording();
    lastSocket().receive({ type: 'error', message: 'The page did not accept the recording within 10 s.' });

    expect(state().status).toBe('idle');
    expect(state().error).toBe('The page did not accept the recording within 10 s.');
  });

  it('keeps recording when an error arrives after the recording started', () => {
    state().startRecording();
    lastSocket().receive({ type: 'session_started', session_id: 'abc', mode: 'auto' });
    lastSocket().receive({ type: 'error', message: 'Unknown action type: teleport' });

    expect(state().status).toBe('recording');
    expect(state().error).toBe('Unknown action type: teleport');
  });

  it('starts again on a new connection after a refused start', () => {
    state().startRecording();
    const refused = lastSocket();
    refused.receive({ type: 'error', message: 'The page did not accept the recording within 10 s.' });

    state().startRecording();
    lastSocket().receive({ type: 'session_started', session_id: 'def', mode: 'auto' });

    expect(MockWebSocket.instances).toHaveLength(2);
    expect(refused.close).toHaveBeenCalled();
    expect(state().status).toBe('recording');
    expect(state().error).toBeNull();
  });
});
