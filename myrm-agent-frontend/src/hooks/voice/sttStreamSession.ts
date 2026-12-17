/**
 * [INPUT]
 * - Browser WebSocket and MediaRecorder
 *
 * [OUTPUT]
 * - openSttStream: opens the streaming STT socket and, once it is open, records the microphone into it
 * - SttStreamOptions / SttStreamCallbacks: what the caller supplies, and what the session reports back
 *
 * [POS]
 * The wire protocol of streaming speech-to-text: a greeting with the key terms, audio chunks up, transcripts and errors down, and a goodbye when the recorder stops. It keeps no recording state; the caller decides what each report means.
 */

const STREAM_CHUNK_MS = 100;
const AUDIO_BITS_PER_SECOND = 64000;

export interface SttStreamOptions {
  stream: MediaStream;
  url: string;
  mimeType: string;
  keyterms: string[];
}

export interface SttStreamCallbacks {
  /** The recorder that feeds the socket; it exists only once the socket has opened. */
  onRecorder: (recorder: MediaRecorder) => void;
  onInterim: (text: string) => void;
  onFinal: (text: string) => void;
  /** The server cannot stream and wants batch transcription from now on. */
  onBatchFallback: () => void;
  onServerError: (message: string) => void;
  onConnectionError: () => void;
  onClose: (event: CloseEvent) => void;
}

interface SttServerMessage {
  type: string;
  text?: string;
  is_final?: boolean;
  message?: string;
  fallback?: string;
}

export function openSttStream(
  { stream, url, mimeType, keyterms }: SttStreamOptions,
  callbacks: SttStreamCallbacks,
): WebSocket {
  const ws = new WebSocket(url);

  ws.onopen = () => {
    ws.send(JSON.stringify({ keyterms }));

    const recorder = new MediaRecorder(stream, { mimeType, audioBitsPerSecond: AUDIO_BITS_PER_SECOND });
    callbacks.onRecorder(recorder);

    recorder.ondataavailable = (e) => {
      if (e.data.size > 0 && ws.readyState === WebSocket.OPEN) {
        ws.send(e.data);
      }
    };

    recorder.onstop = () => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ action: 'close' }));
      }
    };

    recorder.start(STREAM_CHUNK_MS);
  };

  ws.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data as string) as SttServerMessage;
      if (data.type === 'transcript' && data.text) {
        if (data.is_final) {
          callbacks.onFinal(data.text);
        } else {
          callbacks.onInterim(data.text);
        }
      } else if (data.type === 'info' && data.fallback === 'batch') {
        callbacks.onBatchFallback();
      } else if (data.type === 'error') {
        callbacks.onServerError(data.message ?? 'STT error');
      }
    } catch {
      /* ignore malformed messages */
    }
  };

  ws.onerror = callbacks.onConnectionError;
  ws.onclose = callbacks.onClose;

  return ws;
}
