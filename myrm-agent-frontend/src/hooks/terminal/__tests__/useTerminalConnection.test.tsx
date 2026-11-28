/** @vitest-environment jsdom */
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { elapse, startFakeClock, stopFakeClock } from '@/test-utils/fakeClock';
import { FakeWebSocket } from '@/test-utils/fakeWebSocket';
import {
  MAX_RECONNECT_ATTEMPTS,
  RECONNECT_BASE_DELAY_MS,
  RECONNECT_MAX_DELAY_MS,
  reconnectDelay,
  useTerminalConnection,
} from '../useTerminalConnection';

vi.mock('@/services/terminal', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/terminal')>()),
  terminalStreamUrl: (id: string) => `ws://test/terminal/${id}`,
}));

const EXIT_FRAME = (code: number | null) => JSON.stringify({ type: 'exit', exit_code: code });
const bytes = (text: string) => new TextEncoder().encode(text);

function mount(sessionId: string | null = 'term-1') {
  const onOutput = vi.fn();
  const onReset = vi.fn();
  const view = renderHook(({ id }) => useTerminalConnection({ sessionId: id, onOutput, onReset }), {
    initialProps: { id: sessionId },
  });
  return { ...view, onOutput, onReset };
}

const open = () => act(() => FakeWebSocket.last.open());
const drop = (code?: number) => act(() => FakeWebSocket.last.drop(code));

describe('reconnectDelay', () => {
  it('doubles from the base delay up to a ceiling', () => {
    expect([1, 2, 3, 4, 5, 6, 7].map(reconnectDelay)).toEqual([500, 1000, 2000, 4000, 8000, 8000, 8000]);
    expect(reconnectDelay(1)).toBe(RECONNECT_BASE_DELAY_MS);
    expect(reconnectDelay(99)).toBe(RECONNECT_MAX_DELAY_MS);
  });
});

describe('useTerminalConnection', () => {
  beforeEach(() => {
    startFakeClock();
    FakeWebSocket.install();
  });

  afterEach(() => {
    stopFakeClock();
  });

  describe('attaching', () => {
    it('attaches to the stream of the session and is connecting until the handshake completes', () => {
      const { result } = mount('term-1');

      expect(FakeWebSocket.instances).toHaveLength(1);
      expect(FakeWebSocket.last.url).toBe('ws://test/terminal/term-1');
      expect(FakeWebSocket.last.binaryType).toBe('arraybuffer');
      expect(result.current.state).toEqual({ phase: 'connecting' });

      open();

      expect(result.current.state).toEqual({ phase: 'live' });
    });

    it('attaches to nothing without a session', () => {
      const { result } = mount(null);

      expect(FakeWebSocket.instances).toHaveLength(0);
      expect(result.current.state).toEqual({ phase: 'idle' });
    });

    it.each([
      ['a session', 'term-1'],
      ['no session', null],
    ])('does not render again for entering the state it is already in, with %s', (_name, sessionId) => {
      let renders = 0;
      renderHook(() => {
        renders += 1;
        return useTerminalConnection({ sessionId, onOutput: vi.fn(), onReset: vi.fn() });
      });

      expect(renders).toBe(1);
    });

    it('clears the screen on attaching, before it writes what the server replays', () => {
      const { onOutput, onReset } = mount();

      open();
      act(() => FakeWebSocket.last.receive(bytes('$ ls\r\n')));

      expect(onReset).toHaveBeenCalledTimes(1);
      expect(onOutput).toHaveBeenCalledTimes(1);
      expect(new TextDecoder().decode(onOutput.mock.calls[0][0])).toBe('$ ls\r\n');
      expect(onReset.mock.invocationCallOrder[0]).toBeLessThan(onOutput.mock.invocationCallOrder[0]);
    });

    it('attaches to the new terminal, and lets go of the old one, when the session changes', () => {
      const { rerender, result } = mount('term-1');
      const first = FakeWebSocket.last;

      rerender({ id: 'term-2' });

      expect(first.closeCalls).toBe(1);
      expect(FakeWebSocket.last.url).toBe('ws://test/terminal/term-2');
      expect(result.current.state).toEqual({ phase: 'connecting' });
    });

    it('hears nothing more from a terminal it has left', () => {
      const { rerender, onOutput } = mount('term-1');
      const first = FakeWebSocket.last;
      open();
      rerender({ id: 'term-2' });

      act(() => first.receive(bytes('stale')));

      expect(onOutput).not.toHaveBeenCalled();
    });

    it('goes idle, and lets go, when the session goes away', () => {
      const { rerender, result } = mount('term-1');
      const socket = FakeWebSocket.last;
      open();

      rerender({ id: null });

      expect(socket.closeCalls).toBe(1);
      expect(result.current.state).toEqual({ phase: 'idle' });
    });

    it('detaches on unmount without reattaching or reporting anything afterwards', async () => {
      const { unmount, onOutput } = mount();
      const socket = FakeWebSocket.last;
      open();

      unmount();
      expect(socket.closeCalls).toBe(1);
      act(() => socket.receive(bytes('late')));
      act(() => socket.drop(1006));
      await elapse(RECONNECT_MAX_DELAY_MS * 2);

      expect(onOutput).not.toHaveBeenCalled();
      expect(FakeWebSocket.instances).toHaveLength(1);
    });

    it('leaves no retry waiting when it is let go while it waits to try again', () => {
      const { unmount } = mount();
      open();
      const timersBefore = vi.getTimerCount();
      drop(1006);
      expect(vi.getTimerCount()).toBe(timersBefore + 1);

      unmount();

      expect(vi.getTimerCount()).toBe(timersBefore);
    });
  });

  describe('input and size', () => {
    it('sends what was typed as UTF-8 bytes in binary frames', () => {
      const { result } = mount();
      open();

      act(() => result.current.sendInput('echo 你好\r'));

      expect(FakeWebSocket.last.sent.every((frame) => typeof frame !== 'string')).toBe(true);
      expect(FakeWebSocket.last.sentInput).toBe('echo 你好\r');
    });

    it('drops input while it is not attached, since a key replayed later would run something unseen', () => {
      const { result } = mount();

      act(() => result.current.sendInput('rm -rf /'));
      expect(FakeWebSocket.last.sent).toEqual([]);

      open();
      drop(1006);
      act(() => result.current.sendInput('rm -rf /'));

      expect(FakeWebSocket.last.sent).toEqual([]);
    });

    it('sends the size it was given before attaching as soon as it has attached', () => {
      const { result } = mount();
      act(() => result.current.sendResize(100, 30));

      open();

      expect(FakeWebSocket.last.sentControl).toEqual([{ type: 'resize', columns: 100, rows: 30 }]);
    });

    it('sends a new size at once while attached, and again on the next attach', async () => {
      const { result } = mount();
      open();
      act(() => result.current.sendResize(120, 40));
      expect(FakeWebSocket.last.sentControl).toEqual([{ type: 'resize', columns: 120, rows: 40 }]);

      drop(1006);
      await elapse(reconnectDelay(1));
      open();

      expect(FakeWebSocket.last.sentControl).toEqual([{ type: 'resize', columns: 120, rows: 40 }]);
    });
  });

  describe('the end of the terminal', () => {
    it('reports the exit code of the process and does not attach again', async () => {
      const { result } = mount();
      open();

      act(() => FakeWebSocket.last.receive(EXIT_FRAME(3)));
      expect(result.current.state).toEqual({ phase: 'ended', exitCode: 3 });
      drop(1000);
      await elapse(RECONNECT_MAX_DELAY_MS * 2);

      expect(result.current.state).toEqual({ phase: 'ended', exitCode: 3 });
      expect(FakeWebSocket.instances).toHaveLength(1);
    });

    it('treats a normal close without a report as an end with no known code', () => {
      const { result } = mount();
      open();

      drop(1000);

      expect(result.current.state).toEqual({ phase: 'ended', exitCode: null });
    });

    it('does not understand a text frame that is not the exit report, and carries on', () => {
      const { result } = mount();
      open();

      act(() => FakeWebSocket.last.receive('{"type":"hello"}'));
      act(() => FakeWebSocket.last.receive('not json'));
      act(() => FakeWebSocket.last.receive('7'));

      expect(result.current.state).toEqual({ phase: 'live' });
    });

    it.each([
      [4404, 'notFound'],
      [4403, 'unavailable'],
      [1007, 'invalid'],
    ] as const)('stays closed for good after close code %i (%s)', async (code, reason) => {
      const { result } = mount();
      open();

      drop(code);
      await elapse(RECONNECT_MAX_DELAY_MS * 2);

      expect(result.current.state).toEqual({ phase: 'closed', reason });
      expect(FakeWebSocket.instances).toHaveLength(1);
    });
  });

  describe('keeping the attachment across drops', () => {
    it('attaches again after a drop, waits the first delay, and clears the screen for the replay', async () => {
      const { result, onReset } = mount();
      open();

      drop(1006);
      expect(result.current.state).toEqual({ phase: 'reconnecting', attempt: 1 });
      await elapse(reconnectDelay(1) - 1);
      expect(FakeWebSocket.instances).toHaveLength(1);
      await elapse(1);
      expect(FakeWebSocket.instances).toHaveLength(2);
      open();

      expect(result.current.state).toEqual({ phase: 'live' });
      expect(onReset).toHaveBeenCalledTimes(2);
    });

    it('starts counting again after a successful attach', async () => {
      const { result } = mount();
      open();
      drop(1006);
      await elapse(reconnectDelay(1));
      open();

      drop(1006);

      expect(result.current.state).toEqual({ phase: 'reconnecting', attempt: 1 });
    });

    it('retries a client the server cut off for reading too slowly, like any drop', () => {
      const { result } = mount();
      open();

      drop(1013);

      expect(result.current.state).toEqual({ phase: 'reconnecting', attempt: 1 });
    });

    it('backs off up to a ceiling, then asks the person to retry by hand', async () => {
      const { result } = mount();

      for (let attempt = 1; attempt <= MAX_RECONNECT_ATTEMPTS; attempt += 1) {
        drop(1006);
        expect(result.current.state).toEqual({ phase: 'reconnecting', attempt });
        const before = FakeWebSocket.instances.length;
        await elapse(reconnectDelay(attempt) - 1);
        expect(FakeWebSocket.instances).toHaveLength(before);
        await elapse(1);
        expect(FakeWebSocket.instances).toHaveLength(before + 1);
      }
      drop(1006);

      expect(result.current.state).toEqual({ phase: 'closed', reason: 'lost' });
      await elapse(RECONNECT_MAX_DELAY_MS * 2);
      expect(FakeWebSocket.instances).toHaveLength(MAX_RECONNECT_ATTEMPTS + 1);
    });

    it('starts over, with the retries counted afresh, when the person asks', async () => {
      const { result } = mount();
      for (let attempt = 1; attempt <= MAX_RECONNECT_ATTEMPTS; attempt += 1) {
        drop(1006);
        await elapse(reconnectDelay(attempt));
      }
      drop(1006);
      expect(result.current.state).toEqual({ phase: 'closed', reason: 'lost' });
      const before = FakeWebSocket.instances.length;

      act(() => result.current.reconnect());

      expect(FakeWebSocket.instances).toHaveLength(before + 1);
      expect(result.current.state).toEqual({ phase: 'connecting' });
      drop(1006);
      expect(result.current.state).toEqual({ phase: 'reconnecting', attempt: 1 });
    });

    it('tries at once, and only once, when the browser comes back online while it waits', async () => {
      const { result } = mount();
      open();
      drop(1006);
      expect(result.current.state).toEqual({ phase: 'reconnecting', attempt: 1 });

      act(() => {
        window.dispatchEvent(new Event('online'));
      });
      expect(FakeWebSocket.instances).toHaveLength(2);
      await elapse(RECONNECT_MAX_DELAY_MS * 2);

      expect(FakeWebSocket.instances).toHaveLength(2);
    });

    it('does nothing when the browser comes online while attached', () => {
      mount();
      open();

      act(() => {
        window.dispatchEvent(new Event('online'));
      });

      expect(FakeWebSocket.instances).toHaveLength(1);
    });
  });
});
