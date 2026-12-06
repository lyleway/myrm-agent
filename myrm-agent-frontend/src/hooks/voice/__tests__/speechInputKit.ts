/**
 * [INPUT]
 * - @/lib/api::apiRequest, getWsUrl (POS: request entry and socket address builder; replaced by doubles here)
 * - @/lib/mobileRemote::mintVoiceTicket (POS: trades a paired phone's pair token for a voice ticket; replaced by a double here)
 * - @/lib/backend-health (POS: readiness of the local backend; replaced by doubles here)
 * - @/lib/utils/toast::toast (POS: unified toast wrapper; replaced by a double here)
 * - @/hooks/voice/useSpeechInput (POS: speech input over a streaming socket, batch upload or browser recognition)
 *
 * [OUTPUT]
 * - toastError / apiRequest / mintVoiceTicket / isBackendReady / ensureBackendReady / getUserMedia / trackStop: the doubles
 * - MockWebSocket / MockMediaRecorder / MockAudioContext / MockSpeechRecognition: the browser media APIs
 * - installBrowserDoubles: puts the browser doubles in place and resets every double
 * - renderSpeech / begin / lastSocket / lastRecorder / lastRecognition / heard / audioBlob: drive the hook and read what it did
 *
 * [POS]
 * Shared base of the useSpeechInput behaviour tests. It must be imported before anything that loads the hook:
 * vi.mock registers when this module is evaluated. The network, the toast, the backend probe and the browser media APIs
 * are the boundary; the hook's own state machine is real.
 */
import { act, renderHook } from '@testing-library/react';
import { vi } from 'vitest';
import { useSpeechInput } from '../useSpeechInput';

export const toastError = vi.fn();
export const apiRequest = vi.fn<(path: string, init?: RequestInit) => Promise<unknown>>();
export const mintVoiceTicket = vi.fn<() => Promise<string | null>>();
export const isBackendReady = vi.fn<() => boolean>();
export const ensureBackendReady = vi.fn<() => Promise<boolean>>();
export const getUserMedia = vi.fn<() => Promise<MediaStream>>();
export const trackStop = vi.fn();

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));
vi.mock('@/lib/utils/toast', () => ({
  toast: { error: (...args: unknown[]) => toastError(...args) },
}));
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  apiRequest: (path: string, init?: RequestInit) => apiRequest(path, init),
  getWsUrl: (path: string) => `ws://127.0.0.1:8080${path}`,
}));
vi.mock('@/lib/mobileRemote', () => ({
  mintVoiceTicket: () => mintVoiceTicket(),
}));
vi.mock('@/lib/backend-health', () => ({
  isLocalBackendReadyCached: () => isBackendReady(),
  ensureLocalBackendReady: () => ensureBackendReady(),
}));

/** The STT socket: opens on the next microtask, and a test plays the server with `say`. */
export class MockWebSocket {
  static readonly OPEN = 1;
  static instances: MockWebSocket[] = [];
  readyState = MockWebSocket.OPEN;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  send = vi.fn();
  close = vi.fn();

  constructor(readonly url: string) {
    MockWebSocket.instances.push(this);
    queueMicrotask(() => this.onopen?.());
  }

  say(message: object | string): void {
    this.onmessage?.({ data: typeof message === 'string' ? message : JSON.stringify(message) });
  }
}

export class MockMediaRecorder {
  static instances: MockMediaRecorder[] = [];
  static supports: (mimeType: string) => boolean = () => true;
  state: 'inactive' | 'recording' = 'inactive';
  ondataavailable: ((event: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  start = vi.fn(() => {
    this.state = 'recording';
  });
  stop = vi.fn(() => {
    this.state = 'inactive';
    this.onstop?.();
  });

  constructor(
    readonly stream: MediaStream,
    readonly options?: MediaRecorderOptions,
  ) {
    MockMediaRecorder.instances.push(this);
  }

  static isTypeSupported(mimeType: string): boolean {
    return MockMediaRecorder.supports(mimeType);
  }

  /** The recorder hands over a chunk of audio. */
  emit(data: Blob): void {
    this.ondataavailable?.({ data });
  }
}

/** The audio graph: every frequency bin the analyser reads shows `level` (0-255); tones show in `oscillator`. */
export class MockAudioContext {
  static instances: MockAudioContext[] = [];
  static level = 0;
  currentTime = 0;
  readonly destination = {};
  readonly oscillator = {
    connect: vi.fn(),
    start: vi.fn(),
    stop: vi.fn(),
    onended: null as (() => void) | null,
    frequency: { setValueAtTime: vi.fn(), linearRampToValueAtTime: vi.fn() },
  };
  readonly analyser = {
    fftSize: 0,
    smoothingTimeConstant: 0,
    frequencyBinCount: 4,
    getByteFrequencyData: (bins: Uint8Array) => {
      bins.fill(MockAudioContext.level);
    },
  };
  close = vi.fn();
  createOscillator = () => this.oscillator;
  createGain = () => ({ connect: vi.fn(), gain: { setValueAtTime: vi.fn(), linearRampToValueAtTime: vi.fn() } });
  createMediaStreamSource = () => ({ connect: vi.fn() });
  createAnalyser = () => this.analyser;

  constructor() {
    MockAudioContext.instances.push(this);
  }

  /** First frequency of every tone that was played, in order. */
  static tones(): number[] {
    return MockAudioContext.instances
      .filter((context) => context.oscillator.start.mock.calls.length > 0)
      .map((context) => context.oscillator.frequency.setValueAtTime.mock.calls[0][0] as number);
  }
}

export class MockSpeechRecognition {
  static instances: MockSpeechRecognition[] = [];
  continuous = false;
  interimResults = true;
  lang = '';
  onresult: ((event: unknown) => void) | null = null;
  onend: (() => void) | null = null;
  onerror: ((event: { error: string }) => void) | null = null;
  start = vi.fn();
  stop = vi.fn();
  abort = vi.fn();

  constructor() {
    MockSpeechRecognition.instances.push(this);
  }
}

/** What the browser recogniser reports after speech: one result per `[text, isFinal]`, new ones from `resultIndex` on. */
export function heard(parts: Array<[text: string, isFinal: boolean]>, resultIndex = 0): unknown {
  return {
    resultIndex,
    results: parts.map(([transcript, isFinal]) => Object.assign([{ transcript }], { isFinal })),
  };
}

export function audioBlob(bytes: number): Blob {
  return new Blob([new Uint8Array(bytes)]);
}

function audioStream(): MediaStream {
  return { getTracks: () => [{ stop: trackStop }] } as unknown as MediaStream;
}

/** A browser with a microphone, a recorder that supports every format, and no audio graph or speech recogniser. */
export function installBrowserDoubles(): void {
  for (const double of [
    toastError,
    apiRequest,
    mintVoiceTicket,
    isBackendReady,
    ensureBackendReady,
    getUserMedia,
    trackStop,
  ]) {
    double.mockReset();
  }
  mintVoiceTicket.mockResolvedValue(null);
  isBackendReady.mockReturnValue(true);
  ensureBackendReady.mockResolvedValue(true);
  getUserMedia.mockImplementation(async () => audioStream());
  MockWebSocket.instances = [];
  MockMediaRecorder.instances = [];
  MockMediaRecorder.supports = () => true;
  MockAudioContext.instances = [];
  MockAudioContext.level = 0;
  MockSpeechRecognition.instances = [];
  vi.stubGlobal('WebSocket', MockWebSocket);
  vi.stubGlobal('MediaRecorder', MockMediaRecorder);
  vi.stubGlobal('AudioContext', undefined);
  vi.stubGlobal('SpeechRecognition', undefined);
  vi.stubGlobal('webkitSpeechRecognition', undefined);
  Object.defineProperty(globalThis.navigator, 'mediaDevices', { configurable: true, value: { getUserMedia } });
}

type SpeechOptions = Partial<Parameters<typeof useSpeechInput>[0]>;
type SpeechHook = { current: ReturnType<typeof useSpeechInput> };

export function renderSpeech(options: SpeechOptions = {}) {
  const onTranscript = vi.fn();
  const onInterimTranscript = vi.fn();
  const onError = vi.fn();
  const rendered = renderHook(() =>
    useSpeechInput({ onTranscript, onInterimTranscript, onError, minDuration: 0, ...options }),
  );
  return { ...rendered, onTranscript, onInterimTranscript, onError };
}

/** Starts a recording and lets everything it kicks off settle. */
export async function begin(result: SpeechHook): Promise<void> {
  await act(async () => {
    await result.current.startRecording();
  });
}

/** Stops the recording the way the stop button does. */
export async function finish(result: SpeechHook): Promise<void> {
  await act(async () => {
    result.current.stopRecording();
  });
}

function latest<T>(instances: T[], what: string): T {
  const instance = instances.at(-1);
  if (!instance) {
    throw new Error(`no ${what} was created`);
  }
  return instance;
}

export const lastSocket = () => latest(MockWebSocket.instances, 'socket');
export const lastRecorder = () => latest(MockMediaRecorder.instances, 'recorder');
export const lastRecognition = () => latest(MockSpeechRecognition.instances, 'recogniser');
