/** @vitest-environment jsdom */
import { act, createRef } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { elapse, settle, startFakeClock, stopFakeClock } from '@/test-utils/fakeClock';
import { FakeWebSocket } from '@/test-utils/fakeWebSocket';
import { FakeFitAddon, FakeResizeObserver, FakeTerminal, FakeWebLinksAddon, resetXtermFakes } from './xtermFakes';

const mocks = vi.hoisted(() => ({ requestUntrustedLink: vi.fn() }));

vi.mock('@xterm/xterm', async () => ({ Terminal: (await import('./xtermFakes')).FakeTerminal }));
vi.mock('@xterm/addon-fit', async () => ({ FitAddon: (await import('./xtermFakes')).FakeFitAddon }));
vi.mock('@xterm/addon-web-links', async () => ({ WebLinksAddon: (await import('./xtermFakes')).FakeWebLinksAddon }));
vi.mock('@xterm/xterm/css/xterm.css', () => ({}));
vi.mock('@/lib/untrusted-link', () => ({ requestUntrustedLink: mocks.requestUntrustedLink }));
vi.mock('@/services/terminal', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/terminal')>()),
  terminalStreamUrl: (id: string) => `ws://test/terminal/${id}`,
}));

import { reconnectDelay } from '@/hooks/terminal/useTerminalConnection';
import { TerminalView, type TerminalViewHandle } from '../TerminalView';

const bytes = (text: string) => new TextEncoder().encode(text);
const open = () => act(() => FakeWebSocket.last.open());
const resizeFrame = (columns: number, rows: number) => ({ type: 'resize', columns, rows });

describe('TerminalView', () => {
  beforeEach(() => {
    startFakeClock();
    FakeWebSocket.install();
    resetXtermFakes();
    mocks.requestUntrustedLink.mockReset();
    vi.stubGlobal('ResizeObserver', FakeResizeObserver);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    stopFakeClock();
    document.documentElement.className = '';
    document.documentElement.removeAttribute('data-theme');
  });

  describe('the emulator', () => {
    it('draws one terminal in the colours of the app, with fitting and clickable links', () => {
      render(<TerminalView sessionId="s1" />);

      const terminal = FakeTerminal.last;
      expect(FakeTerminal.instances).toHaveLength(1);
      expect(terminal.opened).toBe(screen.getByRole('region', { name: 'screenLabel' }));
      expect(terminal.options.theme?.background).toBe('#ffffff');
      expect(terminal.addons.some((addon) => addon instanceof FakeFitAddon)).toBe(true);
      expect(terminal.addons.some((addon) => addon instanceof FakeWebLinksAddon)).toBe(true);
    });

    it('is built once, however often the view renders or the session changes', () => {
      const { rerender } = render(<TerminalView sessionId="s1" />);

      rerender(<TerminalView sessionId="s1" className="x" />);
      rerender(<TerminalView sessionId="s2" />);

      expect(FakeTerminal.instances).toHaveLength(1);
      expect(FakeTerminal.last.disposed).toBe(false);
    });

    it('is disposed, and detached from the server, when the view goes away', () => {
      const { unmount } = render(<TerminalView sessionId="s1" />);
      const socket = FakeWebSocket.last;
      open();

      unmount();

      expect(FakeTerminal.last.disposed).toBe(true);
      expect(socket.closeCalls).toBe(1);
      expect(FakeResizeObserver.instances.every((observer) => observer.disconnected)).toBe(true);
    });

    it('asks before opening a link a program printed, as for any untrusted link', () => {
      render(<TerminalView sessionId="s1" />);

      FakeWebLinksAddon.last?.handler(new MouseEvent('click'), 'https://example.com/login');

      expect(mocks.requestUntrustedLink).toHaveBeenCalledWith('https://example.com/login', null);
    });

    it('takes the focus at once when asked to', () => {
      render(<TerminalView sessionId="s1" focusOnMount />);

      expect(FakeTerminal.last.focusCalls).toBe(1);
    });

    it('lets its parent focus it and read what was selected', () => {
      const ref = createRef<TerminalViewHandle>();
      render(<TerminalView sessionId="s1" ref={ref} />);
      FakeTerminal.last.selection = 'ls -la';

      ref.current?.focus();

      expect(ref.current?.getSelection()).toBe('ls -la');
      expect(FakeTerminal.last.focusCalls).toBe(1);
    });
  });

  describe('size', () => {
    it('reports its size when it first fits, so a terminal can be opened to fit it', () => {
      FakeFitAddon.nextSize = { cols: 100, rows: 30 };
      const onSize = vi.fn();

      render(<TerminalView sessionId={null} onSize={onSize} />);

      expect(onSize).toHaveBeenLastCalledWith({ columns: 100, rows: 30 });
    });

    it('reports its size even when the default size is already the right one', () => {
      const onSize = vi.fn();

      render(<TerminalView sessionId={null} onSize={onSize} />);

      expect(onSize).toHaveBeenCalledWith({ columns: 80, rows: 24 });
    });

    it('attaches to nothing without a session', () => {
      render(<TerminalView sessionId={null} />);

      expect(FakeWebSocket.instances).toHaveLength(0);
    });

    it('tells the server its size as it attaches', () => {
      FakeFitAddon.nextSize = { cols: 100, rows: 30 };
      render(<TerminalView sessionId="s1" />);

      open();

      expect(FakeWebSocket.last.sentControl).toEqual([resizeFrame(100, 30)]);
    });

    it('tells the server, and its parent, when the grid changes, and refits when its box does', async () => {
      const onSize = vi.fn();
      render(<TerminalView sessionId="s1" onSize={onSize} />);
      open();
      const fit = FakeFitAddon.instances[0];
      const fitsAtMount = fit.fitCalls;

      act(() => FakeTerminal.last.resizeTo(120, 40));
      expect(FakeWebSocket.last.sentControl).toContainEqual(resizeFrame(120, 40));
      expect(onSize).toHaveBeenLastCalledWith({ columns: 120, rows: 40 });

      act(() => FakeResizeObserver.instances[0].trigger());
      expect(fit.fitCalls).toBe(fitsAtMount);
      await elapse(16);
      expect(fit.fitCalls).toBe(fitsAtMount + 1);
    });

    it('refits once, on the next frame, for a burst of changes to its box', async () => {
      render(<TerminalView sessionId={null} />);
      const fit = FakeFitAddon.instances[0];
      const fitsAtMount = fit.fitCalls;

      act(() => {
        FakeResizeObserver.instances[0].trigger();
        FakeResizeObserver.instances[0].trigger();
        FakeResizeObserver.instances[0].trigger();
      });
      await elapse(16);

      expect(fit.fitCalls).toBe(fitsAtMount + 1);
    });

    it('does not refit once it is gone, even if a refit was waiting for the next frame', async () => {
      const { unmount } = render(<TerminalView sessionId={null} />);
      const fit = FakeFitAddon.instances[0];
      const fitsAtMount = fit.fitCalls;
      act(() => FakeResizeObserver.instances[0].trigger());

      unmount();
      await elapse(16);

      expect(fit.fitCalls).toBe(fitsAtMount);
    });

    it('observes the box it is drawn in', () => {
      render(<TerminalView sessionId="s1" />);

      expect(FakeResizeObserver.instances[0].observed).toBe(screen.getByRole('region', { name: 'screenLabel' }));
    });
  });

  describe('the screen', () => {
    it('clears before the server replays the screen, and writes what the server sends', () => {
      render(<TerminalView sessionId="s1" />);
      open();
      act(() => FakeWebSocket.last.receive(bytes('$ ls\r\n')));

      expect(FakeTerminal.last.resetCalls).toBe(1);
      expect(new TextDecoder().decode(FakeTerminal.last.written[0])).toBe('$ ls\r\n');
    });

    it('clears again for the replay when it attaches again after a drop', async () => {
      render(<TerminalView sessionId="s1" />);
      open();

      act(() => FakeWebSocket.last.drop(1006));
      await elapse(reconnectDelay(1));
      open();

      expect(FakeTerminal.last.resetCalls).toBe(2);
    });

    it('clears for the new terminal when the session changes', () => {
      const { rerender } = render(<TerminalView sessionId="s1" />);
      open();

      rerender(<TerminalView sessionId="s2" />);
      open();

      expect(FakeWebSocket.last.url).toBe('ws://test/terminal/s2');
      expect(FakeTerminal.last.resetCalls).toBe(2);
    });
  });

  describe('the keyboard', () => {
    it('sends what is typed to the terminal it is attached to', () => {
      render(<TerminalView sessionId="s1" />);
      open();

      act(() => FakeTerminal.last.type('ls\r'));

      expect(FakeWebSocket.last.sentInput).toBe('ls\r');
    });

    it('sends nothing while it is not attached', () => {
      render(<TerminalView sessionId="s1" />);

      act(() => FakeTerminal.last.type('rm -rf /\r'));

      expect(FakeWebSocket.last.sent).toEqual([]);
    });

    it('sends the keys a touch keyboard lacks, spelled for the mode the program put the cursor keys in', async () => {
      render(<TerminalView sessionId="s1" />);
      open();
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });

      await user.click(screen.getByRole('button', { name: 'keyInterrupt' }));
      await user.click(screen.getByRole('button', { name: 'keyUp' }));
      FakeTerminal.last.modes.applicationCursorKeysMode = true;
      await user.click(screen.getByRole('button', { name: 'keyUp' }));

      expect(FakeWebSocket.last.sentInput).toBe('\x03\x1b[A\x1bOA');
    });

    describe('Ctrl+C', () => {
      const press = (init: KeyboardEventInit & { type?: string } = {}) => {
        const { type = 'keydown', ...rest } = init;
        return FakeTerminal.last.keyHandler?.(new KeyboardEvent(type, { key: 'c', ctrlKey: true, ...rest }));
      };

      beforeEach(() => {
        Object.defineProperty(navigator, 'clipboard', {
          configurable: true,
          value: { writeText: vi.fn().mockResolvedValue(undefined) },
        });
      });

      afterEach(() => {
        Reflect.deleteProperty(navigator, 'clipboard');
      });

      it('copies the selection instead of interrupting when something is selected', () => {
        render(<TerminalView sessionId="s1" />);
        FakeTerminal.last.selection = 'copy me';

        expect(press()).toBe(false);
        expect(navigator.clipboard.writeText).toHaveBeenCalledWith('copy me');
      });

      it('is the interrupt when nothing is selected', () => {
        render(<TerminalView sessionId="s1" />);

        expect(press()).toBe(true);
        expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
      });

      it.each([
        ['Cmd+C, which the browser copies by itself', { metaKey: true }],
        ['the key being released', { type: 'keyup' }],
        ['another letter', { key: 'x' }],
      ])('leaves %s to the emulator even with a selection', (_name, init) => {
        render(<TerminalView sessionId="s1" />);
        FakeTerminal.last.selection = 'copy me';

        expect(press(init)).toBe(true);
        expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
      });

      it('stays the interrupt where the page may not use the clipboard', () => {
        Reflect.deleteProperty(navigator, 'clipboard');
        render(<TerminalView sessionId="s1" />);
        FakeTerminal.last.selection = 'copy me';

        expect(press()).toBe(true);
      });
    });
  });

  describe('the theme', () => {
    it('is redrawn in the other palette when the app switches theme', async () => {
      render(<TerminalView sessionId="s1" />);
      const terminal = FakeTerminal.last;
      const light = terminal.options.theme;

      document.documentElement.classList.add('dark');
      await settle();

      expect(terminal.options.theme).not.toBe(light);
      expect(terminal.options.theme?.background).toBe('#181818');
    });

    it('is not redrawn when the page changes in a way that leaves the colours alone', async () => {
      render(<TerminalView sessionId="s1" />);
      const terminal = FakeTerminal.last;
      const before = terminal.options.theme;

      document.documentElement.setAttribute('data-theme', 'unrelated');
      await settle();

      expect(terminal.options.theme).toBe(before);
    });

    it('stops watching the page once the view is gone', () => {
      const disconnect = vi.spyOn(MutationObserver.prototype, 'disconnect');
      const { unmount } = render(<TerminalView sessionId="s1" />);
      expect(disconnect).not.toHaveBeenCalled();

      unmount();

      expect(disconnect).toHaveBeenCalledTimes(1);
    });
  });

  describe('what it says about the connection', () => {
    it('says it is connecting, then nothing once it is live', () => {
      render(<TerminalView sessionId="s1" />);
      expect(screen.getByRole('status')).toHaveTextContent('connecting');

      open();

      expect(screen.queryByRole('status')).not.toBeInTheDocument();
    });

    it('says the process ended, and how, and tells its parent', () => {
      const onStateChange = vi.fn();
      render(<TerminalView sessionId="s1" onStateChange={onStateChange} />);
      open();

      act(() => FakeWebSocket.last.receive(JSON.stringify({ type: 'exit', exit_code: 2 })));

      expect(screen.getByRole('status')).toHaveTextContent('exitedWithCode');
      expect(onStateChange).toHaveBeenLastCalledWith({ phase: 'ended', exitCode: 2 });
    });

    it('tells its parent each state it passes through, once each', () => {
      const onStateChange = vi.fn();
      render(<TerminalView sessionId="s1" onStateChange={onStateChange} />);
      open();

      expect(onStateChange.mock.calls.map(([state]) => state.phase)).toEqual(['connecting', 'live']);
    });

    it('does not tell its parent again just because the parent rendered again', () => {
      const onStateChange = vi.fn();
      const { rerender } = render(<TerminalView sessionId="s1" onStateChange={onStateChange} />);
      open();
      const calls = onStateChange.mock.calls.length;

      rerender(<TerminalView sessionId="s1" onStateChange={vi.fn()} />);

      expect(onStateChange.mock.calls).toHaveLength(calls);
    });
  });
});
