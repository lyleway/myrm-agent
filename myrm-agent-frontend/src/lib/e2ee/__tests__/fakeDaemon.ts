import { randomBytes as nobleRandomBytes, x25519PublicKey, x25519SharedSecret } from '@/lib/e2ee/curve';
import { vi } from 'vitest';
import { decodeUrlBase64, encodeUrlBase64 } from '../base64';
import { associatedData, FrameReceiver, FrameSender, type FrameContext, type FrameKind } from '../frames';
import {
  E2EE_CONTENT_TYPE,
  E2EE_HANDSHAKE_PATH,
  E2EE_PAIR_HEADER,
  E2EE_PROLOGUE,
  E2EE_PROTOCOL_VERSION,
  E2EE_SESSION_HEADER,
} from '../protocol';
import { NoiseResponderDouble } from './noiseResponderDouble';

export type DaemonRequest = { method: string; path: string; body?: string; pairToken?: string };

export type DaemonReply =
  | { status?: number; json: unknown }
  /** Server-sent events as the application wrote them, each ending in a blank line. */
  | { status?: number; events: string[]; chunkSize?: number }
  /** A reply the desktop did not seal: what an intermediary (or a bug) could produce. */
  | { status?: number; plain: string; contentType: string };

type DesktopSession = { sender: FrameSender; receiver: FrameReceiver };

const encoder = new TextEncoder();
const decoder = new TextDecoder();
const BODY_METHODS = new Set(['POST', 'PUT', 'PATCH']);

function plainJson(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json', ...headers } });
}

/**
 * The desktop at the other end of `fetch`, with real cryptography on its side: a Noise responder, per-session frame
 * state, plaintext handlers and a record of everything that crossed the wire. Tests drive the browser code through
 * `fetch` and assert on what the desktop opened and on what an observer between the two would have captured.
 */
export class FakeDaemon {
  readonly staticSecret = nobleRandomBytes(32);
  readonly publicKeyB64 = encodeUrlBase64(x25519PublicKey(this.staticSecret));
  /** What the desktop opened. */
  readonly seen: DaemonRequest[] = [];
  /** What a relay would capture: every request line, header and body as it left the browser. */
  readonly wire: string[] = [];
  handshakes = 0;
  /** Makes the handshake endpoint answer with this status instead of completing. */
  refuseHandshakeWith: number | null = null;
  respond: (request: DaemonRequest) => DaemonReply = () => ({ json: { ok: true } });
  private readonly sessions = new Map<string, DesktopSession>();
  private nextSession = 1;

  /** The desktop restarted: every session it had is gone. */
  forgetSessions(): void {
    this.sessions.clear();
  }

  readonly fetch = vi.fn(async (input: string, init: RequestInit = {}): Promise<Response> => {
    const method = (init.method ?? 'GET').toUpperCase();
    const path = decodeURIComponent(new URL(input, 'http://desktop.test').pathname);
    const headers = new Headers(init.headers);
    this.wire.push(
      [method, input, JSON.stringify([...headers.entries()]), typeof init.body === 'string' ? init.body : ''].join(
        '\n',
      ),
    );
    if (path === E2EE_HANDSHAKE_PATH) {
      return this.handshake(String(init.body));
    }
    const session = this.sessions.get(headers.get(E2EE_SESSION_HEADER) ?? '');
    if (!session) {
      return plainJson(409, { detail: 'E2EE session expired', code: 'e2ee_session_unknown' });
    }
    const context: FrameContext = { method, path };
    try {
      const request = this.open(session, context, headers, typeof init.body === 'string' ? init.body : undefined);
      this.seen.push(request);
      return this.seal(session, context, this.respond(request));
    } catch {
      return plainJson(400, { detail: 'E2EE decrypt failed' });
    }
  });

  private handshake(rawBody: string): Response {
    this.handshakes += 1;
    if (this.refuseHandshakeWith !== null) {
      return plainJson(this.refuseHandshakeWith, { detail: 'refused' }, { Upgrade: 'myrm-e2ee/2' });
    }
    const hello = JSON.parse(rawBody) as { version?: number; msg?: string };
    if (hello.version !== E2EE_PROTOCOL_VERSION || !hello.msg) {
      return plainJson(426, { detail: { code: 'e2ee_upgrade_required' } });
    }
    const responder = new NoiseResponderDouble(E2EE_PROLOGUE, this.staticSecret);
    try {
      responder.readMessage(decodeUrlBase64(hello.msg));
    } catch {
      return plainJson(400, { detail: 'E2EE handshake failed' });
    }
    const sessionId = `session-${this.nextSession++}`;
    const reply = responder.writeMessage(encoder.encode(sessionId));
    const keys = responder.split();
    this.sessions.set(sessionId, {
      sender: new FrameSender(keys.responderToInitiator),
      receiver: new FrameReceiver(keys.initiatorToResponder),
    });
    return plainJson(200, {
      data: { type: 'e2ee_ready', version: E2EE_PROTOCOL_VERSION, msg: encodeUrlBase64(reply) },
    });
  }

  private open(session: DesktopSession, context: FrameContext, headers: Headers, rawBody?: string): DaemonRequest {
    const request: DaemonRequest = { method: context.method, path: context.path };
    const pair = headers.get(E2EE_PAIR_HEADER);
    if (pair) {
      request.pairToken = decoder.decode(session.receiver.open(decodeUrlBase64(pair), associatedData('pair', context)));
    }
    if (rawBody && BODY_METHODS.has(context.method)) {
      const envelope = JSON.parse(rawBody) as { v: number; c: string };
      request.body = decoder.decode(
        session.receiver.open(decodeUrlBase64(envelope.c), associatedData('body', context)),
      );
    }
    return request;
  }

  private envelope(session: DesktopSession, kind: FrameKind, context: FrameContext, plaintext: string): string {
    const frame = session.sender.seal(encoder.encode(plaintext), associatedData(kind, context));
    return JSON.stringify({ v: 2, c: encodeUrlBase64(frame) });
  }

  private seal(session: DesktopSession, context: FrameContext, reply: DaemonReply): Response {
    const status = reply.status ?? 200;
    if ('plain' in reply) {
      return new Response(reply.plain, { status, headers: { 'content-type': reply.contentType } });
    }
    if ('events' in reply) {
      const wire = reply.events
        .map((event) => `event: e2ee_frame\ndata: ${this.envelope(session, 'event', context, event)}\n\n`)
        .join('');
      return new Response(chunked(encoder.encode(wire), reply.chunkSize), {
        status,
        headers: { 'content-type': 'text/event-stream; charset=utf-8' },
      });
    }
    return new Response(this.envelope(session, 'json', context, JSON.stringify(reply.json)), {
      status,
      headers: { 'content-type': E2EE_CONTENT_TYPE, 'cache-control': 'no-store' },
    });
  }
}

/** A body that arrives in pieces of `size` bytes, so that events and multi-byte characters can straddle chunks. */
function chunked(bytes: Uint8Array, size = bytes.length): ReadableStream<Uint8Array> {
  let offset = 0;
  return new ReadableStream<Uint8Array>({
    pull(controller) {
      if (offset >= bytes.length) {
        controller.close();
        return;
      }
      controller.enqueue(bytes.slice(offset, offset + size));
      offset += size;
    },
  });
}
