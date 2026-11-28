'use client';

/**
 * [INPUT]
 * - @/services/terminal::terminalStreamUrl, parseTerminalTextFrame, encodeResizeFrame, TERMINAL_CLOSE (POS: the stream protocol)
 *
 * [OUTPUT]
 * - TerminalConnectionState / TerminalClosedReason: Where the attachment to a terminal stands
 * - useTerminalConnection: Attaches to a terminal's stream, keeps the attachment across drops, relays input and size
 * - reconnectDelay, RECONNECT_BASE_DELAY_MS, RECONNECT_MAX_DELAY_MS, MAX_RECONNECT_ATTEMPTS: The retry policy
 *
 * [POS]
 * Connection half of the terminal view. The server keeps a terminal alive without a client, so a drop (network, laptop
 * sleep, a slow reader being cut off) is answered by attaching again; the server then replays what the screen showed,
 * which is why the view is reset on every attach. A terminal that is gone, not offered or spoken to wrongly is final.
 * The socket and its retries live in `openStream`, a plain function, so the hook only ties one stream to a render.
 */

import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react';
import { TERMINAL_CLOSE, encodeResizeFrame, parseTerminalTextFrame, terminalStreamUrl } from '@/services/terminal';

/** Why attaching stopped for good: no more terminal, no terminal offered, a protocol fault, or the retries ran out. */
export type TerminalClosedReason = 'notFound' | 'unavailable' | 'invalid' | 'lost';

export type TerminalConnectionState =
  | { phase: 'idle' }
  | { phase: 'connecting' }
  | { phase: 'live' }
  | { phase: 'reconnecting'; attempt: number }
  | { phase: 'ended'; exitCode: number | null }
  | { phase: 'closed'; reason: TerminalClosedReason };

export const RECONNECT_BASE_DELAY_MS = 500;
export const RECONNECT_MAX_DELAY_MS = 8000;
/** Roughly forty seconds of trying before the person is asked to retry by hand. */
export const MAX_RECONNECT_ATTEMPTS = 8;

interface UseTerminalConnectionOptions {
  /** The terminal to attach to; null attaches to nothing. */
  sessionId: string | null;
  /** A piece of the terminal's output, to be written to the emulator. */
  onOutput: (data: Uint8Array) => void;
  /** The emulator is about to be shown the whole screen again: it clears first. */
  onReset: () => void;
}

export interface TerminalConnection {
  state: TerminalConnectionState;
  /** What the person typed. Dropped while not attached: a keystroke replayed later would run something unseen. */
  sendInput: (data: string) => void;
  sendResize: (columns: number, rows: number) => void;
  /** Starts again after the retries ran out. */
  reconnect: () => void;
}

interface Size {
  columns: number;
  rows: number;
}

interface StreamListener {
  onState: (state: TerminalConnectionState) => void;
  onOutput: (data: Uint8Array) => void;
  onReset: () => void;
}

interface Stream {
  send: (data: string) => void;
  resize: (columns: number, rows: number) => void;
  /** Lets go of the socket and of any retry waiting; nothing is reported afterwards. */
  close: () => void;
}

const FINAL_CLOSE_REASONS: Partial<Record<number, TerminalClosedReason>> = {
  [TERMINAL_CLOSE.notFound]: 'notFound',
  [TERMINAL_CLOSE.notAvailable]: 'unavailable',
  [TERMINAL_CLOSE.invalidFrame]: 'invalid',
};

export function reconnectDelay(attempt: number): number {
  return Math.min(RECONNECT_BASE_DELAY_MS * 2 ** (attempt - 1), RECONNECT_MAX_DELAY_MS);
}

const encoder = new TextEncoder();

const sameState = (a: TerminalConnectionState, b: TerminalConnectionState): boolean =>
  JSON.stringify(a) === JSON.stringify(b);

/**
 * Attaches to a terminal's stream and keeps it attached until the terminal ends or `close` is called. `currentSize`
 * is asked on every attach, because the view may have been resized while the stream was down.
 */
function openStream(sessionId: string, listener: StreamListener, currentSize: () => Size | null): Stream {
  let socket: WebSocket | null = null;
  let closed = false;
  let finished = false;
  let attempt = 0;
  let retryTimer: ReturnType<typeof setTimeout> | null = null;

  const finish = (next: TerminalConnectionState) => {
    finished = true;
    listener.onState(next);
  };

  const scheduleRetry = () => {
    attempt += 1;
    if (attempt > MAX_RECONNECT_ATTEMPTS) {
      finish({ phase: 'closed', reason: 'lost' });
      return;
    }
    listener.onState({ phase: 'reconnecting', attempt });
    retryTimer = setTimeout(attach, reconnectDelay(attempt));
  };

  function attach(): void {
    retryTimer = null;
    if (closed || finished) {
      return;
    }
    const current = new WebSocket(terminalStreamUrl(sessionId));
    current.binaryType = 'arraybuffer';
    socket = current;
    // A socket that was replaced or discarded may still deliver events; only the current one is heard.
    const isCurrent = () => !closed && socket === current;

    current.onopen = () => {
      if (!isCurrent()) {
        return;
      }
      attempt = 0;
      listener.onReset();
      const size = currentSize();
      if (size) {
        current.send(encodeResizeFrame(size.columns, size.rows));
      }
      listener.onState({ phase: 'live' });
    };

    current.onmessage = (event: MessageEvent<string | ArrayBuffer>) => {
      if (!isCurrent()) {
        return;
      }
      if (typeof event.data === 'string') {
        const frame = parseTerminalTextFrame(event.data);
        if (frame) {
          finish({ phase: 'ended', exitCode: frame.exitCode });
        }
        return;
      }
      listener.onOutput(new Uint8Array(event.data));
    };

    current.onclose = (event: CloseEvent) => {
      if (!isCurrent() || finished) {
        return;
      }
      socket = null;
      const reason = FINAL_CLOSE_REASONS[event.code];
      if (reason) {
        finish({ phase: 'closed', reason });
      } else if (event.code === TERMINAL_CLOSE.normal) {
        // The server ends a stream normally only after reporting the exit; a bare close is still an end.
        finish({ phase: 'ended', exitCode: null });
      } else {
        scheduleRetry();
      }
    };
  }

  // Coming back online is the moment a waiting retry is most likely to succeed.
  const retryNow = () => {
    if (retryTimer !== null) {
      clearTimeout(retryTimer);
      attach();
    }
  };

  listener.onState({ phase: 'connecting' });
  window.addEventListener('online', retryNow);
  attach();

  return {
    send: (data) => {
      if (socket?.readyState === WebSocket.OPEN) {
        socket.send(encoder.encode(data));
      }
    },
    resize: (columns, rows) => {
      if (socket?.readyState === WebSocket.OPEN) {
        socket.send(encodeResizeFrame(columns, rows));
      }
    },
    close: () => {
      closed = true;
      window.removeEventListener('online', retryNow);
      if (retryTimer !== null) {
        clearTimeout(retryTimer);
      }
      const open = socket;
      socket = null;
      open?.close();
    },
  };
}

export function useTerminalConnection({
  sessionId,
  onOutput,
  onReset,
}: UseTerminalConnectionOptions): TerminalConnection {
  const [state, setState] = useState<TerminalConnectionState>({ phase: sessionId ? 'connecting' : 'idle' });
  const [attachRound, setAttachRound] = useState(0);
  const streamRef = useRef<Stream | null>(null);
  const sizeRef = useRef<Size | null>(null);
  // The stream outlives a render, so what it calls is the latest of these rather than what the render that opened it had.
  const handleOutput = useEffectEvent(onOutput);
  const handleReset = useEffectEvent(onReset);

  useEffect(() => {
    // Entering the state it is already in changes nothing, so it must not render or notify again.
    const enter = (next: TerminalConnectionState) => setState((current) => (sameState(current, next) ? current : next));
    if (!sessionId) {
      enter({ phase: 'idle' });
      return undefined;
    }
    const stream = openStream(
      sessionId,
      { onState: enter, onOutput: (data) => handleOutput(data), onReset: () => handleReset() },
      () => sizeRef.current,
    );
    streamRef.current = stream;
    return () => {
      streamRef.current = null;
      stream.close();
    };
    // `attachRound` restarts the attachment after the retries ran out.
  }, [sessionId, attachRound]);

  const sendInput = useCallback((data: string) => streamRef.current?.send(data), []);

  const sendResize = useCallback((columns: number, rows: number) => {
    sizeRef.current = { columns, rows };
    streamRef.current?.resize(columns, rows);
  }, []);

  const reconnect = useCallback(() => setAttachRound((round) => round + 1), []);

  return { state, sendInput, sendResize, reconnect };
}
