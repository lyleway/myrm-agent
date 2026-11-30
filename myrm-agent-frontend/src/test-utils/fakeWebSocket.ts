/**
 * [OUTPUT]
 * FakeWebSocket: 由测试驱动握手、收帧与断开的 WebSocket 替身；记录构造出的每个实例与每次 send。
 *
 * [POS]
 * 前端测试的 WebSocket 层。`FakeWebSocket.install()` 把它装成全局 `WebSocket`；测试用 `open` / `receive` / `drop`
 * 扮演服务端，用 `sent` / `closeCalls` 断言客户端做了什么。需要 `vi.unstubAllGlobals()` 清理（`stopFakeClock` 已含）。
 */

import { vi } from 'vitest';

export class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  static instances: FakeWebSocket[] = [];

  /** Installs the fake as the global `WebSocket` and forgets the sockets of earlier tests. */
  static install(): void {
    FakeWebSocket.instances = [];
    vi.stubGlobal('WebSocket', FakeWebSocket);
  }

  /** The most recently constructed socket. */
  static get last(): FakeWebSocket {
    const socket = FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
    if (!socket) {
      throw new Error('No WebSocket was constructed');
    }
    return socket;
  }

  readonly url: string;
  binaryType: BinaryType = 'blob';
  readyState: number = FakeWebSocket.CONNECTING;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  readonly sent: Array<string | Uint8Array> = [];
  closeCalls = 0;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  send(data: string | Uint8Array): void {
    if (this.readyState !== FakeWebSocket.OPEN) {
      throw new Error('WebSocket is not open');
    }
    this.sent.push(data);
  }

  close(): void {
    this.closeCalls += 1;
    this.readyState = FakeWebSocket.CLOSED;
  }

  /** The handshake completed. */
  open(): void {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.(new Event('open'));
  }

  /** The server sent a frame: text as given, bytes as the ArrayBuffer a browser delivers for `arraybuffer`. */
  receive(data: string | Uint8Array): void {
    const payload =
      typeof data === 'string' ? data : data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength);
    this.onmessage?.({ data: payload } as MessageEvent);
  }

  /** The connection ended with `code`, from either side. */
  drop(code = 1006): void {
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.({ code } as CloseEvent);
  }

  /** What was sent as text frames, parsed. */
  get sentControl(): unknown[] {
    return this.sent.filter((frame): frame is string => typeof frame === 'string').map((frame) => JSON.parse(frame));
  }

  /** What was sent as binary frames, decoded as UTF-8 and joined. */
  get sentInput(): string {
    const decoder = new TextDecoder();
    return this.sent
      .filter((frame): frame is Uint8Array => typeof frame !== 'string')
      .map((frame) => decoder.decode(frame))
      .join('');
  }
}
