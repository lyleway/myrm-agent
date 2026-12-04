/**
 * The chat store reaches the request layer only through the shared loader.
 *
 * Real scenario: the E2E bridge starts loading the layer when a dev page mounts and a send waits for it before the
 * message is handed over. That moves the wait out of the send only while the store asks the same loader: a second
 * `import()` of the layer in the store would fetch its own lazy chunks on the first send, after the bridge reported
 * the layer loaded, and the first send of a cold page would stall again.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

import useChatStore from '@/store/useChatStore';

const loader = vi.hoisted(() => ({ loadMessageRequest: vi.fn() }));

vi.mock('@/store/chat/messageRequestLoader', () => loader);

beforeEach(() => {
  loader.loadMessageRequest.mockReset();
});

describe('useChatStore request layer', () => {
  it('sends through the layer the loader returns', async () => {
    const sendMessage = vi.fn().mockResolvedValue(true);
    loader.loadMessageRequest.mockResolvedValue({ sendMessage });

    await expect(useChatStore.getState().sendMessage('hello', 'msg-1')).resolves.toBe(true);

    expect(loader.loadMessageRequest).toHaveBeenCalledTimes(1);
    expect(sendMessage).toHaveBeenCalledTimes(1);
  });

  it('recovers an interrupted approval stream through the layer the loader returns', async () => {
    const attachForHitlRecovery = vi.fn().mockResolvedValue({ attached: true, queueLen: 2, source: 'api' });
    loader.loadMessageRequest.mockResolvedValue({ attachForHitlRecovery });

    await expect(useChatStore.getState().recoverHitlStream('chat-1')).resolves.toEqual({
      ok: true,
      attached: true,
      queueLen: 2,
      source: 'api',
    });

    expect(loader.loadMessageRequest).toHaveBeenCalledTimes(1);
    expect(attachForHitlRecovery).toHaveBeenCalledWith('chat-1', expect.any(Object), expect.any(Function));
  });
});
