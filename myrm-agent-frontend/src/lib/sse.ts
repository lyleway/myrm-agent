/**
 * [INPUT]
 * - 浏览器原生 fetch 与 ReadableStream (POS: SSE 传输)
 *
 * [OUTPUT]
 * - fetchEventSource: 带鉴权头、取消、Last-Event-ID 续传与重试的 SSE 客户端。
 *
 * [POS]
 * 替代 @microsoft/fetch-event-source：保留事件解析、retry 字段、Last-Event-ID 请求头与 onerror 延迟重连语义，
 * 不依赖第三方包与隐藏页面恢复逻辑。
 */

export interface SSEMessage {
  data: string;
  event: string;
  id: string;
  retry?: number;
}

export interface FetchEventSourceOptions {
  method?: string;
  headers?: Record<string, string>;
  credentials?: RequestCredentials;
  body?: BodyInit | null;
  signal?: AbortSignal;
  openWhenHidden?: boolean;
  onopen: (response: Response) => Promise<void> | void;
  onmessage: (event: SSEMessage) => void;
  onerror?: (error: unknown) => number | void;
  onclose?: () => void;
  fetch?: typeof fetch;
}

const DEFAULT_RETRY_INTERVAL_MS = 1000;

function newMessage(): SSEMessage {
  return { data: '', event: '', id: '' };
}

function dispatchLine(line: string, message: SSEMessage, onMessage: (event: SSEMessage) => void, setRetry: (ms: number) => void): SSEMessage {
  if (line === '') {
    onMessage(message);
    return newMessage();
  }
  if (line.startsWith(':')) {
    return message;
  }
  const colon = line.indexOf(':');
  const field = colon === -1 ? line : line.slice(0, colon);
  let value = colon === -1 ? '' : line.slice(colon + 1);
  if (value.startsWith(' ')) {
    value = value.slice(1);
  }
  switch (field) {
    case 'data':
      message.data = message.data ? `${message.data}\n${value}` : value;
      break;
    case 'event':
      message.event = value;
      break;
    case 'id':
      message.id = value;
      break;
    case 'retry': {
      const retry = Number.parseInt(value, 10);
      if (!Number.isNaN(retry)) {
        message.retry = retry;
        setRetry(retry);
      }
      break;
    }
    default:
      break;
  }
  return message;
}

async function readEventStream(
  body: ReadableStream<Uint8Array>,
  onMessage: (event: SSEMessage) => void,
  setRetry: (ms: number) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let message = newMessage();

  const processLine = (line: string) => {
    message = dispatchLine(line, message, onMessage, setRetry);
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      while (buffer.length > 0) {
        const lf = buffer.indexOf('\n');
        const cr = buffer.indexOf('\r');
        let cut = -1;
        let skip = 1;
        if (cr >= 0 && (lf === -1 || cr < lf)) {
          if (cr === buffer.length - 1) {
            break;
          }
          cut = cr;
          skip = buffer[cr + 1] === '\n' ? 2 : 1;
        } else if (lf >= 0) {
          cut = lf;
        } else {
          break;
        }
        const line = buffer.slice(0, cut);
        buffer = buffer.slice(cut + skip);
        processLine(line);
      }
    }
    buffer += decoder.decode();
    if (buffer.length > 0) {
      for (const line of buffer.split(/\r\n|\r|\n/)) {
        processLine(line);
      }
    }
  } finally {
    reader.releaseLock();
  }
}

export function fetchEventSource(input: string, options: FetchEventSourceOptions): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    const fetchImpl = options.fetch ?? globalThis.fetch.bind(globalThis);
    const headers: Record<string, string> = { ...(options.headers ?? {}) };
    if (!headers.accept && !headers.Accept) {
      headers.accept = 'text/event-stream';
    }

    let disposed = false;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let retryInterval = DEFAULT_RETRY_INTERVAL_MS;
    let currentController: AbortController | null = null;

    const dispose = () => {
      if (disposed) {
        return;
      }
      disposed = true;
      if (retryTimer !== undefined) {
        clearTimeout(retryTimer);
        retryTimer = undefined;
      }
      currentController?.abort();
      currentController = null;
      options.signal?.removeEventListener('abort', handleAbort);
    };

    const handleAbort = () => {
      dispose();
      resolve();
    };

    if (options.signal) {
      if (options.signal.aborted) {
        resolve();
        return;
      }
      options.signal.addEventListener('abort', handleAbort);
    }

    const scheduleRetry = (error: unknown) => {
      if (disposed) {
        return;
      }
      try {
        const delay = options.onerror?.(error) ?? retryInterval;
        if (retryTimer !== undefined) {
          clearTimeout(retryTimer);
        }
        retryTimer = setTimeout(() => {
          retryTimer = undefined;
          void create();
        }, delay);
      } catch (innerError) {
        dispose();
        reject(innerError);
      }
    };

    async function create(): Promise<void> {
      if (disposed) {
        return;
      }
      currentController = new AbortController();
      try {
        const response = await fetchImpl(input, {
          method: options.method,
          headers,
          credentials: options.credentials,
          body: options.body,
          signal: currentController.signal,
        });
        await options.onopen(response);
        if (!response.body) {
          throw new Error('Event stream response has no body');
        }
        await readEventStream(
          response.body,
          (event) => {
            if (event.id) {
              headers['Last-Event-ID'] = event.id;
            } else {
              delete headers['Last-Event-ID'];
            }
            if (event.retry !== undefined) {
              retryInterval = event.retry;
            }
            options.onmessage(event);
          },
          (interval) => {
            retryInterval = interval;
          },
        );
        options.onclose?.();
        dispose();
        resolve();
      } catch (error) {
        if (disposed || currentController?.signal.aborted) {
          return;
        }
        scheduleRetry(error);
      }
    }

    void create();
  });
}
