'use client';

/**
 * [INPUT]
 * - @xterm/xterm, @xterm/addon-fit, @xterm/addon-web-links (POS: the emulator, fitting to its box, clickable links)
 * - @/hooks/terminal/useTerminalConnection (POS: the attachment to a terminal's stream)
 * - @/lib/untrusted-link::requestUntrustedLink (POS: terminal output is untrusted, so a link in it asks like any other)
 * - @/services/terminal::TerminalSize (type only)
 * - ./terminalTheme, ./terminalKeys, ./TerminalHelperKeys, ./TerminalStatusBanner
 * - useTranslations from next-intl (namespace: 'terminal')
 *
 * [OUTPUT]
 * - TerminalView: A terminal emulator attached to one server-side terminal
 * - TerminalViewHandle: What a parent may ask of it
 *
 * [POS]
 * The screen and keyboard of every terminal in the app (the workbench shell, the login of an agent's CLI). It owns the
 * emulator, keeps it fitted to its box and coloured like the app, and reports its size so a terminal can be opened to fit.
 * The server holds the process, so unmounting this view detaches without ending anything. Load it through
 * `LazyTerminalView`: the emulator is large and only ever drawn in a browser.
 */

import '@xterm/xterm/css/xterm.css';
import { FitAddon } from '@xterm/addon-fit';
import { WebLinksAddon } from '@xterm/addon-web-links';
import { Terminal, type ITerminalOptions } from '@xterm/xterm';
import { useTranslations } from 'next-intl';
import { useCallback, useEffect, useEffectEvent, useImperativeHandle, useRef, type Ref } from 'react';
import { useTerminalConnection, type TerminalConnectionState } from '@/hooks/terminal/useTerminalConnection';
import { requestUntrustedLink } from '@/lib/untrusted-link';
import type { TerminalSize } from '@/services/terminal';
import { cn } from '@/lib/utils/classnameUtils';
import { TerminalHelperKeys } from './TerminalHelperKeys';
import { TerminalStatusBanner } from './TerminalStatusBanner';
import { helperKeySequence, type HelperKey } from './terminalKeys';
import { readTerminalTheme, watchTerminalTheme } from './terminalTheme';

export interface TerminalViewHandle {
  focus: () => void;
  /** The text selected on the screen; empty when nothing is. */
  getSelection: () => string;
}

interface TerminalViewProps {
  /** The terminal to show. Null shows an empty screen, whose size is still reported so a terminal can be opened to fit it. */
  sessionId: string | null;
  onSize?: (size: TerminalSize) => void;
  onStateChange?: (state: TerminalConnectionState) => void;
  /** Takes the keyboard focus when it appears, so the person can type at once. */
  focusOnMount?: boolean;
  className?: string;
  ref?: Ref<TerminalViewHandle>;
}

const TERMINAL_OPTIONS: ITerminalOptions = {
  cursorBlink: true,
  fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace',
  fontSize: 13,
  lineHeight: 1.25,
  scrollback: 5000,
};

/** Runs `callback` on the next frame, once however often it is asked for. */
function frameScheduler(callback: () => void) {
  let frame = 0;
  return {
    schedule: () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(callback);
    },
    cancel: () => cancelAnimationFrame(frame),
  };
}

export function TerminalView({
  sessionId,
  onSize,
  onStateChange,
  focusOnMount = false,
  className,
  ref,
}: TerminalViewProps) {
  const t = useTranslations('terminal');
  const hostRef = useRef<HTMLElement>(null);
  const termRef = useRef<Terminal | null>(null);

  const { state, sendInput, sendResize, reconnect } = useTerminalConnection({
    sessionId,
    onOutput: (data) => termRef.current?.write(data),
    onReset: () => termRef.current?.reset(),
  });

  // The emulator is built once and outlives every render, so what it calls is the latest of these, not what the render
  // that built it had.
  const handleInput = useEffectEvent(sendInput);
  const handleResize = useEffectEvent((columns: number, rows: number) => {
    sendResize(columns, rows);
    onSize?.({ columns, rows });
  });
  const wantsFocus = useEffectEvent(() => focusOnMount);
  const reportState = useEffectEvent((next: TerminalConnectionState) => onStateChange?.(next));

  useImperativeHandle(
    ref,
    () => ({
      focus: () => termRef.current?.focus(),
      getSelection: () => termRef.current?.getSelection() ?? '',
    }),
    [],
  );

  useEffect(() => {
    const host = hostRef.current;
    if (!host) {
      return undefined;
    }
    const theme = readTerminalTheme(host);
    const term = new Terminal({ ...TERMINAL_OPTIONS, theme });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.loadAddon(new WebLinksAddon((_event, uri) => requestUntrustedLink(uri, null)));
    term.open(host);
    termRef.current = term;

    // Ctrl+C is the interrupt key, so it copies only when something is selected, as in other terminals of this kind.
    term.attachCustomKeyEventHandler((event) => {
      const copies = event.type === 'keydown' && event.ctrlKey && !event.metaKey && event.key.toLowerCase() === 'c';
      if (copies && term.hasSelection() && navigator.clipboard?.writeText) {
        void navigator.clipboard.writeText(term.getSelection());
        return false;
      }
      return true;
    });

    const dataSubscription = term.onData((data) => handleInput(data));
    const resizeSubscription = term.onResize(({ cols, rows }) => handleResize(cols, rows));

    const refit = frameScheduler(() => fit.fit());
    const sizeObserver = new ResizeObserver(refit.schedule);
    sizeObserver.observe(host);
    // A web font arriving changes the size of a cell, and with it how many fit.
    void document.fonts?.ready.then(refit.schedule);

    const stopWatchingTheme = watchTerminalTheme(host, theme, (next) => {
      term.options.theme = next;
    });

    // The first fit is immediate (a resize event only follows a change, and the default size may already be right),
    // and its size is what a terminal opened for this view starts with.
    fit.fit();
    handleResize(term.cols, term.rows);
    if (wantsFocus()) {
      term.focus();
    }

    return () => {
      refit.cancel();
      sizeObserver.disconnect();
      stopWatchingTheme();
      dataSubscription.dispose();
      resizeSubscription.dispose();
      termRef.current = null;
      term.dispose();
    };
  }, []);

  useEffect(() => {
    reportState(state);
  }, [state]);

  const pressHelperKey = useCallback(
    (key: HelperKey) => sendInput(helperKeySequence(key, termRef.current?.modes.applicationCursorKeysMode ?? false)),
    [sendInput],
  );

  return (
    <div className={cn('relative flex h-full min-h-0 flex-col', className)}>
      {/* The fit addon subtracts the padding of the emulator's own element, not of its parent, so the padding is set there. */}
      <section
        ref={hostRef}
        aria-label={t('screenLabel')}
        className="min-h-0 flex-1 overflow-hidden bg-card [&_.xterm]:p-2"
      />
      <TerminalStatusBanner state={state} onRetry={reconnect} />
      <TerminalHelperKeys onKey={pressHelperKey} />
    </div>
  );
}
