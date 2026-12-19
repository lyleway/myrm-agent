/**
 * [INPUT]
 * - @/lib/api::apiRequest (POS: the token and transcript requests; replaced by a double here)
 *
 * [OUTPUT]
 * - world / resetWorld: everything the browser was asked to create during a connect, and the answers a test still owes
 * - deferred / flush / liveResources: drive the awaited steps one at a time and count what is still held
 * - installDirectVoiceBrowser: puts the browser objects a direct voice connect uses in place
 * - answerToken / grantMicrophone: answer the token request and the microphone prompt the hook is waiting on
 *
 * [POS]
 * Shared base of the hang-up tests of the direct voice hooks (OpenAI Realtime over WebRTC, Gemini Live over a
 * WebSocket). Each step a connect awaits (token, microphone prompt, offer, SDP request) stays pending until the test
 * answers it, so a test can hang up at exactly one of them. It must be imported before anything that loads a hook:
 * vi.mock registers when this module is evaluated. The network and the browser media objects are the boundary; the
 * hooks' own state machine is real.
 */
import { act } from '@testing-library/react';
import { vi } from 'vitest';

export interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (reason: unknown) => void;
}

export function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

type Listener = (event?: unknown) => void;

class FakeTarget {
  private readonly listeners = new Map<string, Listener[]>();

  addEventListener(type: string, listener: Listener): void {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }

  emit(type: string, event?: unknown): void {
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
  }
}

export class FakeStream {
  readonly tracks = [
    {
      live: true,
      stop() {
        this.live = false;
      },
    },
  ];

  getTracks() {
    return this.tracks;
  }

  getAudioTracks() {
    return this.tracks;
  }
}

class FakeChannel extends FakeTarget {
  readyState = 'connecting';
  close = vi.fn();
}

export class FakePeerConnection extends FakeTarget {
  connectionState = 'new';
  closed = false;
  readonly channel = new FakeChannel();
  addTrack = vi.fn();
  createDataChannel = vi.fn(() => this.channel);
  createOffer = vi.fn(async () => {
    await world.offerGate?.promise;
    return { type: 'offer', sdp: 'offer-sdp' };
  });
  setLocalDescription = vi.fn(async () => undefined);
  setRemoteDescription = vi.fn(async () => undefined);
  // The browser reports nothing when the page itself closes a peer connection.
  close = vi.fn(() => {
    this.closed = true;
    this.connectionState = 'closed';
  });

  constructor() {
    super();
    world.peers.push(this);
  }
}

export class FakeSocket extends FakeTarget {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 3;
  readyState = FakeSocket.CONNECTING;
  readonly sent: string[] = [];
  send = vi.fn((data: string) => {
    this.sent.push(data);
  });
  close = vi.fn(() => {
    this.readyState = FakeSocket.CLOSED;
  });

  constructor(readonly url: string) {
    super();
    world.sockets.push(this);
  }

  /** The handshake completes. */
  open(): void {
    this.readyState = FakeSocket.OPEN;
    this.emit('open');
  }
}

export class FakeAudioContext {
  closed = false;
  state = 'running';
  sampleRate = 48000;
  currentTime = 0;
  destination = {};
  close = vi.fn(async () => {
    this.closed = true;
    this.state = 'closed';
  });
  createMediaStreamSource = vi.fn(() => ({ connect: vi.fn() }));
  createScriptProcessor = vi.fn(() => ({ connect: vi.fn(), disconnect: vi.fn(), onaudioprocess: null }));

  constructor() {
    world.audioContexts.push(this);
  }
}

export interface SdpRequest {
  secret: string;
  answer: Deferred<Pick<Response, 'ok' | 'status' | 'text'>>;
}

export interface TokenRequest {
  path: string;
  answer: Deferred<unknown>;
}

export interface MicrophonePrompt {
  answer: Deferred<FakeStream>;
}

export const world = {
  peers: [] as FakePeerConnection[],
  sockets: [] as FakeSocket[],
  audioContexts: [] as FakeAudioContext[],
  streams: [] as FakeStream[],
  tokenRequests: [] as TokenRequest[],
  microphonePrompts: [] as MicrophonePrompt[],
  sdpRequests: [] as SdpRequest[],
  /** While set, every `createOffer` waits for it. */
  offerGate: null as Deferred<void> | null,
};

export const apiRequest = vi.fn(async (path: string): Promise<unknown> => {
  if (!path.endsWith('-token')) {
    return {};
  }
  const answer = deferred<unknown>();
  world.tokenRequests.push({ path, answer });
  return answer.promise;
});

vi.mock('@/lib/api', () => ({ apiRequest: (path: string) => apiRequest(path) }));

const getUserMedia = vi.fn(() => {
  const answer = deferred<FakeStream>();
  world.microphonePrompts.push({ answer });
  return answer.promise;
});

const fetchSdp = vi.fn((_url: string, init: RequestInit) => {
  const answer = deferred<Pick<Response, 'ok' | 'status' | 'text'>>();
  const authorization = (init.headers as Record<string, string>).Authorization;
  world.sdpRequests.push({ secret: authorization.replace('Bearer ', ''), answer });
  return answer.promise;
});

export function resetWorld(): void {
  world.peers.length = 0;
  world.sockets.length = 0;
  world.audioContexts.length = 0;
  world.streams.length = 0;
  world.tokenRequests.length = 0;
  world.microphonePrompts.length = 0;
  world.sdpRequests.length = 0;
  world.offerGate = null;
  apiRequest.mockClear();
  getUserMedia.mockClear();
  fetchSdp.mockClear();
  document.body.innerHTML = '';
}

export function installDirectVoiceBrowser(): void {
  vi.stubGlobal('RTCPeerConnection', FakePeerConnection);
  vi.stubGlobal('WebSocket', FakeSocket);
  vi.stubGlobal('AudioContext', FakeAudioContext);
  vi.stubGlobal('fetch', fetchSdp);
  Object.defineProperty(navigator, 'mediaDevices', { value: { getUserMedia }, configurable: true });
}

export function removeDirectVoiceBrowser(): void {
  vi.unstubAllGlobals();
  Reflect.deleteProperty(navigator, 'mediaDevices');
}

export const microphoneRequests = () => getUserMedia.mock.calls.length;
export const sdpRequestCount = () => fetchSdp.mock.calls.length;

/** Lets every step that can run now run: the awaited steps of a connect settle on microtasks. */
export async function flush(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

/** Same as `flush` while fake timers are installed. */
export async function flushFake(): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
}

export async function answerToken(index: number, token: unknown, settle: () => Promise<void> = flush): Promise<void> {
  world.tokenRequests[index].answer.resolve(token);
  await settle();
}

export async function grantMicrophone(index: number, settle: () => Promise<void> = flush): Promise<FakeStream> {
  const stream = new FakeStream();
  world.streams.push(stream);
  world.microphonePrompts[index].answer.resolve(stream);
  await settle();
  return stream;
}

/** What a connect left open: each count is something the user would still be paying for or heard through. */
export function liveResources() {
  return {
    peers: world.peers.filter((peer) => !peer.closed).length,
    sockets: world.sockets.filter((socket) => socket.readyState !== FakeSocket.CLOSED).length,
    audioContexts: world.audioContexts.filter((context) => !context.closed).length,
    microphoneTracks: world.streams.flatMap((stream) => stream.tracks).filter((track) => track.live).length,
    audioElements: document.querySelectorAll('audio').length,
  };
}
