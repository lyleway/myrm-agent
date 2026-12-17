'use client';

/**
 * [INPUT]
 * - @/lib/api::apiRequest, ApiError (POS: the frontend's unified request entry; the batch upload goes through it)
 * - @/lib/backend-health::ensureLocalBackendReady, isLocalBackendReadyCached (POS: local backend readiness gate)
 * - @/lib/utils/toast::toast (POS: toast wrapper)
 * - ./sttSocketUrl::prepareSttSocketUrl (POS: builds the streaming STT socket address, with a one-minute voice ticket for a paired phone)
 * - ./sttStreamSession::openSttStream (POS: the streaming STT socket protocol)
 * - ./browserSpeechSession::startBrowserRecognition (POS: the browser's own recogniser, run to its final words)
 * - ./speechAudioAnalysis::startAudioAnalysis (POS: microphone level meter and silence detector)
 * - ./speechInputPlatform::getSupportedMimeType, getBrowserSpeechRecognition, CaptureUnavailableError, playTone (POS: browser capability probes and the feedback tone)
 * - ./useSpeechPttEvents::useSpeechPttEvents (POS: answers the global push-to-talk events, bridged by useVoicePttListener)
 * - Browser MediaRecorder
 *
 * [OUTPUT]
 * - useSpeechInput: speech-to-text input state and controls (`state`, `elapsed`, `audioLevel`, `interimText`, `toggle`, `startRecording`, `stopRecording`, `onPointerDown`, `onPointerUp`, `isSupported`, `mode`)
 * - SpeechState / SpeechMode / SttBackend: state, trigger-mode and backend vocabulary of the hook
 *
 * [POS]
 * Speech-to-text input over three backends: audio streamed over a WebSocket to the backend's STT proxy (when keyterms
 * are given or the backend is not known yet), the finished recording uploaded to the batch endpoint, or the browser's
 * own speech recognition. While the local backend is not ready a start is refused with a notice instead of recording
 * blind (browser recognition excepted), and silence ends a recording against a threshold calibrated to the room's noise.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { apiRequest, ApiError } from '@/lib/api';
import { ensureLocalBackendReady, isLocalBackendReadyCached } from '@/lib/backend-health';
import { toast } from '@/lib/utils/toast';
import { startBrowserRecognition } from './browserSpeechSession';
import { startAudioAnalysis, type AudioAnalysis } from './speechAudioAnalysis';
import {
  CaptureUnavailableError,
  getBrowserSpeechRecognition,
  getSupportedMimeType,
  playTone,
} from './speechInputPlatform';
import { prepareSttSocketUrl } from './sttSocketUrl';
import { openSttStream } from './sttStreamSession';
import { useSpeechPttEvents } from './useSpeechPttEvents';

export type SpeechState = 'idle' | 'recording' | 'transcribing';
export type SpeechMode = 'toggle' | 'push-to-talk';
export type SttBackend = 'server' | 'browser' | 'unknown';

interface TranscribeResult {
  text: string;
  language: string | null;
  duration: number | null;
}

interface UseSpeechInputOptions {
  onTranscript: (text: string) => void;
  onInterimTranscript?: (text: string) => void;
  onError?: (error: string) => void;
  maxDuration?: number;
  silenceTimeout?: number;
  silenceThreshold?: number;
  minDuration?: number;
  mode?: SpeechMode;
  enableSounds?: boolean;
  keyterms?: string[];
  sttBackend?: SttBackend;
}

const DEFAULT_SILENCE_TIMEOUT_MS = 2000;
const DEFAULT_SILENCE_THRESHOLD = 0.01;
const DEFAULT_MIN_DURATION_MS = 500;

export function useSpeechInput({
  onTranscript,
  onInterimTranscript,
  onError,
  maxDuration = 60,
  silenceTimeout = DEFAULT_SILENCE_TIMEOUT_MS,
  silenceThreshold = DEFAULT_SILENCE_THRESHOLD,
  minDuration = DEFAULT_MIN_DURATION_MS,
  mode = 'toggle',
  enableSounds = false,
  keyterms,
  sttBackend = 'unknown',
}: UseSpeechInputOptions) {
  const tVoice = useTranslations('voice');
  const [state, setState] = useState<SpeechState>('idle');
  const [elapsed, setElapsed] = useState(0);
  const [audioLevel, setAudioLevel] = useState(0);
  const [interimText, setInterimText] = useState('');

  const sttBackendRef = useRef<SttBackend>(sttBackend);
  useEffect(() => {
    sttBackendRef.current = sttBackend;
  }, [sttBackend]);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const startTimeRef = useRef(0);
  const recognitionRef = useRef<SpeechRecognition | null>(null);
  const analysisRef = useRef<AudioAnalysis | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const stateRef = useRef(state);
  useEffect(() => {
    stateRef.current = state;
  }, [state]);
  // The audio analysis outlives renders; it must stop via the latest stopRecording.
  const stopRecordingRef = useRef<() => void>(() => {});

  const cleanup = useCallback(() => {
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (wsRef.current) {
      try {
        wsRef.current.close();
      } catch {
        /* ignore */
      }
      wsRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    if (recognitionRef.current) {
      try {
        recognitionRef.current.abort();
      } catch {
        /* ignore */
      }
      recognitionRef.current = null;
    }
    if (analysisRef.current) {
      analysisRef.current.stop();
      analysisRef.current = null;
    }
    recorderRef.current = null;
    chunksRef.current = [];
    setElapsed(0);
    setAudioLevel(0);
    setInterimText('');
  }, []);

  useEffect(() => cleanup, [cleanup]);

  const setupAudioAnalysis = useCallback(
    (stream: MediaStream) => {
      analysisRef.current = startAudioAnalysis(stream, {
        silenceThreshold,
        silenceTimeout,
        minDuration,
        onLevel: setAudioLevel,
        recordingAgeMs: () => Date.now() - startTimeRef.current,
        isRecording: () => stateRef.current === 'recording',
        onSilence: () => stopRecordingRef.current(),
      });
    },
    [silenceThreshold, silenceTimeout, minDuration],
  );

  const notifyLocalSttUnavailable = useCallback(() => {
    toast.error(tVoice('localSttUnavailableTitle'), {
      description: tVoice('localSttUnavailableDesc'),
    });
  }, [tVoice]);

  const notifyHostNotReady = useCallback(() => {
    toast.error(tVoice('hostNotReadyTitle'), {
      description: tVoice('hostNotReadyDesc'),
    });
    void ensureLocalBackendReady();
  }, [tVoice]);

  const handleSttErrorMessage = useCallback(
    (message: string) => {
      if (message.includes('local-stt') || message.includes('Local STT is not installed')) {
        notifyLocalSttUnavailable();
        return;
      }
      onError?.(message);
    },
    [notifyLocalSttUnavailable, onError],
  );

  // ── WebSocket streaming STT (Deepgram via backend proxy) ──

  const startStreamingSTT = useCallback(
    (stream: MediaStream, wsUrl: string, mimeType: string) => {
      wsRef.current = openSttStream(
        { stream, url: wsUrl, mimeType, keyterms: keyterms ?? [] },
        {
          onRecorder: (recorder) => {
            recorderRef.current = recorder;
          },
          onInterim: (text) => {
            setInterimText(text);
            onInterimTranscript?.(text);
          },
          onFinal: (text) => {
            setInterimText('');
            onTranscript(text);
          },
          onBatchFallback: () => {
            sttBackendRef.current = 'server';
          },
          onServerError: handleSttErrorMessage,
          onConnectionError: () => {
            wsRef.current = null;
            onError?.('STT streaming connection failed');
          },
          onClose: (event) => {
            wsRef.current = null;
            if (stateRef.current === 'recording') {
              if (recorderRef.current?.state === 'recording') {
                recorderRef.current.stop();
              }
              cleanup();

              if (event.code !== 1000) {
                sttBackendRef.current = 'server';
              }
              setState('idle');
            }
          },
        },
      );
    },
    [keyterms, onTranscript, onInterimTranscript, handleSttErrorMessage, cleanup, onError],
  );

  // ── Server-side STT (MediaRecorder → upload) ──

  const transcribeViaServer = useCallback(
    async (blob: Blob) => {
      setState('transcribing');
      try {
        const formData = new FormData();
        const ext = blob.type.includes('webm') ? 'webm' : blob.type.includes('ogg') ? 'ogg' : 'mp4';
        formData.append('file', blob, `recording.${ext}`);

        const result = await apiRequest<TranscribeResult>('/stt/transcribe', {
          method: 'POST',
          body: formData,
        });
        if (result.text) {
          sttBackendRef.current = 'server';
          onTranscript(result.text);
        }
      } catch (err) {
        if (err instanceof ApiError && err.code === 400) {
          sttBackendRef.current = 'browser';
          onError?.('STT not configured, switching to browser speech recognition');
        } else if (err instanceof ApiError && err.code === 503) {
          notifyLocalSttUnavailable();
        } else {
          const msg = err instanceof Error ? err.message : 'Transcription failed';
          onError?.(msg);
        }
      } finally {
        setState('idle');
      }
    },
    [onTranscript, onError, notifyLocalSttUnavailable],
  );

  const startServerRecording = useCallback(
    async (stream: MediaStream, openSocketUrl: (() => Promise<string>) | null) => {
      const mimeType = getSupportedMimeType();
      if (!mimeType) {
        throw new CaptureUnavailableError('Browser does not support audio recording');
      }

      if (openSocketUrl) {
        startStreamingSTT(stream, await openSocketUrl(), mimeType);
        return;
      }

      const recorder = new MediaRecorder(stream, { mimeType });
      recorderRef.current = recorder;
      chunksRef.current = [];

      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) {
          chunksRef.current.push(e.data);
        }
      };

      recorder.onstop = () => {
        const blob = new Blob(chunksRef.current, { type: mimeType });
        cleanup();
        if (blob.size > 1024) {
          transcribeViaServer(blob);
        } else {
          setState('idle');
        }
      };

      recorder.start(250);
    },
    [cleanup, transcribeViaServer, startStreamingSTT],
  );

  // ── Browser-native STT (Web Speech API) ──

  const startBrowserRecording = useCallback(() => {
    startBrowserRecognition({
      onRecognition: (recognition) => {
        recognitionRef.current = recognition;
      },
      onEnd: (text) => {
        cleanup();
        if (text) {
          onTranscript(text);
        }
        setState('idle');
      },
      onError: (error) => {
        cleanup();
        if (error) {
          onError?.(`Speech recognition error: ${error}`);
        }
        setState('idle');
      },
    });
  }, [onTranscript, onError, cleanup]);

  // ── Unified start/stop ──

  const stopRecording = useCallback(() => {
    const elapsedMs = Date.now() - startTimeRef.current;
    if (elapsedMs < minDuration && startTimeRef.current > 0) {
      cleanup();
      onError?.('tooShort');
      setState('idle');
      return;
    }

    if (enableSounds) {
      playTone(880, 440, 150);
    }

    if (recorderRef.current?.state === 'recording') {
      recorderRef.current.stop();
    }
    if (recognitionRef.current) {
      recognitionRef.current.stop();
    }
  }, [minDuration, enableSounds, cleanup, onError]);

  useEffect(() => {
    stopRecordingRef.current = stopRecording;
  }, [stopRecording]);

  const startRecording = useCallback(async () => {
    if (stateRef.current !== 'idle') {
      return;
    }

    // VoiceModeHostReadyGate: Fast-fail if host backend is not ready (exempting browser Web Speech STT)
    if (sttBackendRef.current !== 'browser' && !isLocalBackendReadyCached()) {
      if (enableSounds) {
        playTone(300, 150, 150);
      }
      notifyHostNotReady();
      return;
    }

    try {
      setState('recording');
      startTimeRef.current = Date.now();

      if (enableSounds) {
        playTone(440, 880, 150);
      }

      if (sttBackendRef.current === 'browser') {
        startBrowserRecording();
      } else {
        const useStreaming = (keyterms != null && keyterms.length > 0) || sttBackendRef.current === 'unknown';
        // A paired phone's voice ticket is traded for while the microphone prompt is open.
        const openSocketUrl = useStreaming ? prepareSttSocketUrl() : null;
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        streamRef.current = stream;
        setupAudioAnalysis(stream);
        await startServerRecording(stream, openSocketUrl);
      }

      timerRef.current = setInterval(() => {
        const secs = Math.floor((Date.now() - startTimeRef.current) / 1000);
        setElapsed(secs);
        if (secs >= maxDuration) {
          stopRecording();
        }
      }, 200);
    } catch (error) {
      cleanup();
      onError?.(error instanceof CaptureUnavailableError ? error.message : 'Microphone access denied');
      setState('idle');
    }
  }, [
    maxDuration,
    enableSounds,
    keyterms,
    onError,
    cleanup,
    startServerRecording,
    startBrowserRecording,
    setupAudioAnalysis,
    stopRecording,
    notifyHostNotReady,
  ]);

  const toggle = useCallback(() => {
    if (state === 'recording') {
      stopRecording();
    } else if (state === 'idle') {
      startRecording();
    }
  }, [state, startRecording, stopRecording]);

  // ── Push-to-talk handlers ──

  const onPointerDown = useCallback(() => {
    if (mode === 'push-to-talk') {
      startRecording();
    }
  }, [mode, startRecording]);

  const onPointerUp = useCallback(() => {
    if (mode === 'push-to-talk' && stateRef.current === 'recording') {
      stopRecording();
    }
  }, [mode, stopRecording]);

  // ── Global PTT shortcut bridge (Tauri desktop) ──
  useSpeechPttEvents(stateRef, startRecording, stopRecording);

  const isSupported = useMemo(() => {
    if (typeof window === 'undefined') {
      return false;
    }
    const hasMediaRecorder = !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== 'undefined';
    const hasSpeechRecognition = !!getBrowserSpeechRecognition();
    return hasMediaRecorder || hasSpeechRecognition;
  }, []);

  return {
    state,
    elapsed,
    audioLevel,
    interimText,
    toggle,
    startRecording,
    stopRecording,
    onPointerDown,
    onPointerUp,
    isSupported,
    mode,
  };
}
