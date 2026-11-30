import { E2EECryptoError, E2EEUnsupportedRequestError } from './errors';
import type { FrameContext } from './frames';
import { E2EE_CONTENT_TYPE, E2EE_EVENT_NAME, E2EE_PAIR_HEADER, E2EE_SESSION_HEADER, type Transport } from './protocol';
import { parseEnvelope, type E2EESession } from './session';

/** Methods whose body the desktop opens; a body on any other method would travel in the clear, so it is refused. */
const BODY_METHODS = new Set(['POST', 'PUT', 'PATCH']);
/** Responses that carry no body by definition. */
const BODYLESS_STATUSES = new Set([204, 205, 304]);
const EVENT_DELIMITER = /\r?\n\r?\n/;

const encoder = new TextEncoder();
const utf8 = new TextDecoder('utf-8', { fatal: true });

export type SealedFetchOptions = {
  /** The pair token of this page; it travels sealed, as its own frame. */
  pairToken?: string;
  send?: Transport;
};

/** The method and decoded path the desktop's router sees, which is what every frame of the exchange is bound to. */
export function frameContextOf(method: string, url: string): FrameContext {
  try {
    // Only the path matters, so a relative URL can be resolved against any origin.
    return { method: method.toUpperCase(), path: decodeURIComponent(new URL(url, 'http://localhost').pathname) };
  } catch {
    throw new E2EEUnsupportedRequestError('The request path cannot be bound to a secure frame');
  }
}

function mediaTypeOf(response: Response): string {
  return (response.headers.get('content-type') ?? '').split(';')[0]?.trim().toLowerCase() ?? '';
}

function sealRequest(
  session: E2EESession,
  context: FrameContext,
  init: RequestInit,
  pairToken: string | undefined,
): RequestInit {
  const headers = new Headers(init.headers);
  headers.set(E2EE_SESSION_HEADER, session.sessionId);
  if (pairToken) {
    headers.set(E2EE_PAIR_HEADER, session.seal('pair', context, encoder.encode(pairToken)));
  }
  let body = init.body;
  if (body !== undefined && body !== null) {
    if (typeof body !== 'string' || !BODY_METHODS.has(context.method)) {
      throw new E2EEUnsupportedRequestError('Only a text body on POST, PUT and PATCH can be sealed');
    }
    if (body.length > 0) {
      body = session.sealEnvelope('body', context, encoder.encode(body));
      headers.set('Content-Type', E2EE_CONTENT_TYPE);
    }
  }
  return { ...init, headers, body };
}

async function openJsonResponse(session: E2EESession, response: Response, context: FrameContext): Promise<Response> {
  const plaintext = utf8.decode(session.open('json', context, parseEnvelope(await response.text())));
  const headers = new Headers(response.headers);
  headers.set('content-type', 'application/json');
  headers.delete('content-length');
  return new Response(plaintext, { status: response.status, statusText: response.statusText, headers });
}

/** The sealed frame of an `e2ee_frame` event, or `null` for a block that carries nothing (a comment, a relay's keepalive). */
function frameOfEvent(block: string): string | null {
  let name = '';
  const data: string[] = [];
  for (const line of block.split(/\r?\n/)) {
    if (line.startsWith('event:')) {
      name = line.slice('event:'.length).trim();
    } else if (line.startsWith('data:')) {
      data.push(line.slice('data:'.length).replace(/^ /, ''));
    }
  }
  if (data.length === 0 && !name) {
    return null;
  }
  if (name !== E2EE_EVENT_NAME) {
    // Whatever was not sealed by the desktop was added on the way, and the page must not act on it.
    throw new E2EECryptoError('Unsealed event on a secure stream');
  }
  return parseEnvelope(data.join('\n'));
}

/** Turns a stream of sealed events back into the plain event stream the desktop wrote. */
function openEventStream(session: E2EESession, body: ReadableStream<Uint8Array>, context: FrameContext) {
  const decoder = new TextDecoder();
  let buffer = '';
  return body.pipeThrough(
    new TransformStream<Uint8Array, Uint8Array>({
      transform(chunk, controller) {
        buffer += decoder.decode(chunk, { stream: true });
        for (let match = EVENT_DELIMITER.exec(buffer); match; match = EVENT_DELIMITER.exec(buffer)) {
          const block = buffer.slice(0, match.index);
          buffer = buffer.slice(match.index + match[0].length);
          const frame = frameOfEvent(block);
          if (frame !== null) {
            controller.enqueue(session.open('event', context, frame));
          }
        }
      },
    }),
  );
}

/**
 * An unsealed answer to a request on a secure session is only acceptable when it says nothing: a 2xx with content
 * could have been written by anyone between the page and the desktop. Errors from layers that sit before the
 * desktop's sealing (a refused session, an authentication failure) arrive unsealed and carry no user data.
 */
async function acceptPlainResponse(response: Response): Promise<Response> {
  if (!response.ok || BODYLESS_STATUSES.has(response.status)) {
    return response;
  }
  if ((await response.clone().arrayBuffer()).byteLength > 0) {
    throw new E2EECryptoError('Unsealed response on a secure session');
  }
  return response;
}

async function openResponse(session: E2EESession, response: Response, context: FrameContext): Promise<Response> {
  const mediaType = mediaTypeOf(response);
  if (mediaType === E2EE_CONTENT_TYPE) {
    return openJsonResponse(session, response, context);
  }
  if (mediaType === 'text/event-stream' && response.ok && response.body) {
    const headers = new Headers(response.headers);
    headers.delete('content-length');
    return new Response(openEventStream(session, response.body, context), {
      status: response.status,
      statusText: response.statusText,
      headers,
    });
  }
  return acceptPlainResponse(response);
}

/**
 * `fetch` over a secure session: the request's body and pair token leave sealed, and whatever the desktop answers
 * is opened before the caller sees it, so callers read plain JSON and plain event streams as if nothing sat between.
 * The request goes out before the first `await`, so a page that is closing can still send one.
 */
export async function sealedFetch(
  session: E2EESession,
  url: string,
  init: RequestInit = {},
  { pairToken, send = fetch }: SealedFetchOptions = {},
): Promise<Response> {
  const context = frameContextOf(init.method ?? 'GET', url);
  const response = await send(url, sealRequest(session, context, init, pairToken));
  return openResponse(session, response, context);
}
