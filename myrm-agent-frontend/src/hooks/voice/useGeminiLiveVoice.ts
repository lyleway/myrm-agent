/**
 * [INPUT]
 * - @/lib/api::apiRequest (POS: API request utilities)
 * - ./useConnectionAttempt::useConnectionAttempt (POS: tells the connect step still wanted from one the user hung up on)
 * - ./voiceTimezone::withSessionTimezone (POS: the user's zone for the session clock)
 *
 * [OUTPUT]
 * - useGeminiLiveVoice: Gemini Live WebSocket voice session hook
 *
 * [POS]
 * Gemini Multimodal Live API WebSocket integration. Connects browser directly
 * to Google for sub-300ms voice latency via WebSocket + AudioWorklet. A hang-up or unmount while the connection is
 * still being set up releases whatever arrives afterwards (microphone, socket) and reports nothing.
 */

'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { apiRequest } from '@/lib/api';
import { useConnectionAttempt } from './useConnectionAttempt';
import { withSessionTimezone } from './voiceTimezone';

export type GeminiLiveState = 'idle' | 'connecting' | 'listening' | 'thinking' | 'speaking' | 'error';

interface GeminiFunctionDeclaration {
  name: string;
  description: string;
  parameters: Record<string, unknown>;
}

interface GeminiLiveTokenResponse {
  ws_url: string;
  model: string;
  instructions: string | null;
  tools: GeminiFunctionDeclaration[];
}

interface UseGeminiLiveVoiceOptions {
  enabled: boolean;
  agentId?: string;
  chatId?: string;
  model?: string;
  onTranscript?: (entry: { role: 'user' | 'assistant'; text: string }) => void;
  onToolCall?: (name: string, args: Record<string, unknown>) => void;
  onError?: (error: string) => void;
  onFallback?: () => void;
}

interface UseGeminiLiveVoiceReturn {
  state: GeminiLiveState;
  connect: () => void;
  disconnect: () => void;
  interimText: string;
  responseText: string;
}

const CONNECT_TIMEOUT_MS = 5000;
const AUDIO_SAMPLE_RATE_INPUT = 16000;
const AUDIO_SAMPLE_RATE_OUTPUT = 24000;

export function useGeminiLiveVoice(options: UseGeminiLiveVoiceOptions): UseGeminiLiveVoiceReturn {
  const { enabled, agentId, chatId, model, onTranscript, onError, onFallback, onToolCall } = options;

  const [state, setState] = useState<GeminiLiveState>('idle');
  const [interimText, setInterimText] = useState('');
  const [responseText, setResponseText] = useState('');

  const wsRef = useRef<WebSocket | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const processorNodeRef = useRef<ScriptProcessorNode | null>(null);
  const mediaRef = useRef<MediaStream | null>(null);
  const { begin: beginAttempt, end: endAttempt } = useConnectionAttempt();
  const transcriptBufferRef = useRef<Array<{ role: 'user' | 'assistant'; text: string }>>([]);
  const audioQueueRef = useRef<ArrayBuffer[]>([]);
  const nextPlayTimeRef = useRef(0);

  const cleanup = useCallback(() => {
    endAttempt();
    wsRef.current?.close();
    wsRef.current = null;
    processorNodeRef.current?.disconnect();
    processorNodeRef.current = null;
    void audioCtxRef.current?.close();
    audioCtxRef.current = null;
    mediaRef.current?.getTracks().forEach((t) => t.stop());
    mediaRef.current = null;
    audioQueueRef.current = [];
    nextPlayTimeRef.current = 0;
  }, [endAttempt]);

  const scheduleAudioChunk = useCallback((pcmData: ArrayBuffer) => {
    const ctx = audioCtxRef.current;
    if (!ctx || ctx.state === 'closed') {
      return;
    }

    const samples = new Int16Array(pcmData);
    const float32 = new Float32Array(samples.length);
    for (let i = 0; i < samples.length; i++) {
      float32[i] = samples[i] / 32768;
    }

    const buffer = ctx.createBuffer(1, float32.length, AUDIO_SAMPLE_RATE_OUTPUT);
    buffer.copyToChannel(float32, 0);

    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);

    const now = ctx.currentTime;
    const startTime = Math.max(now, nextPlayTimeRef.current);
    source.start(startTime);
    nextPlayTimeRef.current = startTime + buffer.duration;
  }, []);

  const processAudioQueue = useCallback(() => {
    while (audioQueueRef.current.length > 0) {
      const chunk = audioQueueRef.current.shift();
      if (!chunk) {
        break;
      }
      scheduleAudioChunk(chunk);
    }
  }, [scheduleAudioChunk]);

  const persistTranscript = useCallback(async () => {
    if (!chatId || transcriptBufferRef.current.length === 0) {
      return;
    }
    try {
      await apiRequest('/voice/realtime-transcript', {
        method: 'POST',
        body: JSON.stringify({ chat_id: chatId, entries: transcriptBufferRef.current }),
      });
    } catch {
      /* best-effort */
    }
    transcriptBufferRef.current = [];
  }, [chatId]);

  const executeToolCall = useCallback(
    async (name: string, args: Record<string, unknown>, _callId: string) => {
      onToolCall?.(name, args);
      try {
        const resp = await apiRequest<{ result: unknown; error: string | null }>('/voice/realtime-tool-exec', {
          method: 'POST',
          body: JSON.stringify({ tool_name: name, arguments: args, agent_id: agentId, chat_id: chatId }),
        });
        return resp.error ? `Error: ${resp.error}` : JSON.stringify(resp.result);
      } catch (err) {
        return `Tool execution failed: ${err}`;
      }
    },
    [agentId, chatId, onToolCall],
  );

  const startAudioCapture = useCallback(() => {
    const media = mediaRef.current;
    const ws = wsRef.current;
    const audioCtx = audioCtxRef.current;
    if (!media || !ws || !audioCtx) {
      return;
    }

    const source = audioCtx.createMediaStreamSource(media);
    const processor = audioCtx.createScriptProcessor(4096, 1, 1);

    processor.onaudioprocess = (e) => {
      if (ws.readyState !== WebSocket.OPEN) {
        return;
      }
      const inputData = e.inputBuffer.getChannelData(0);

      const ratio = audioCtx.sampleRate / AUDIO_SAMPLE_RATE_INPUT;
      const outputLength = Math.floor(inputData.length / ratio);
      const pcm16 = new Int16Array(outputLength);

      for (let i = 0; i < outputLength; i++) {
        const sample = inputData[Math.floor(i * ratio)];
        pcm16[i] = Math.max(-32768, Math.min(32767, Math.floor(sample * 32768)));
      }

      const base64 = btoa(String.fromCharCode(...new Uint8Array(pcm16.buffer)));
      ws.send(
        JSON.stringify({
          realtimeInput: {
            mediaChunks: [{ mimeType: 'audio/pcm;rate=16000', data: base64 }],
          },
        }),
      );
    };

    source.connect(processor);
    processor.connect(audioCtx.destination);
    processorNodeRef.current = processor;
  }, []);

  const handleServerMessage = useCallback(
    async (data: unknown) => {
      let msg: Record<string, unknown>;
      try {
        if (data instanceof Blob) {
          const text = await data.text();
          msg = JSON.parse(text);
        } else {
          msg = JSON.parse(String(data));
        }
      } catch {
        return;
      }

      if (msg.setupComplete) {
        setState('listening');
        startAudioCapture();
        return;
      }

      const serverContent = msg.serverContent as Record<string, unknown> | undefined;
      if (serverContent) {
        const parts = (serverContent.modelTurn as Record<string, unknown>)?.parts as
          Array<Record<string, unknown>> | undefined;
        if (parts) {
          for (const part of parts) {
            if (part.inlineData) {
              const inlineData = part.inlineData as Record<string, string>;
              if (inlineData.mimeType?.startsWith('audio/')) {
                const audioBytes = Uint8Array.from(atob(inlineData.data), (c) => c.charCodeAt(0));
                audioQueueRef.current.push(audioBytes.buffer);
                processAudioQueue();
                setState('speaking');
              }
            }
            if (typeof part.text === 'string' && part.text) {
              setResponseText(part.text);
              onTranscript?.({ role: 'assistant', text: part.text });
              transcriptBufferRef.current.push({ role: 'assistant', text: part.text });
            }
          }
        }
        if (serverContent.turnComplete) {
          setState('listening');
        }
      }

      const toolCall = msg.toolCall as Record<string, unknown> | undefined;
      if (toolCall) {
        const functionCalls = toolCall.functionCalls as Array<Record<string, unknown>> | undefined;
        if (functionCalls) {
          setState('thinking');
          const responses: Array<Record<string, unknown>> = [];
          for (const fc of functionCalls) {
            const name = String(fc.name || '');
            const id = String(fc.id || '');
            const args = (fc.args || {}) as Record<string, unknown>;
            const result = await executeToolCall(name, args, id);
            responses.push({ id, name, response: { result } });
          }
          wsRef.current?.send(JSON.stringify({ toolResponse: { functionResponses: responses } }));
        }
      }

      const transcription = msg.serverContent as Record<string, unknown> | undefined;
      if (transcription?.inputTranscription) {
        const text = String(transcription.inputTranscription);
        setInterimText(text);
        setState('thinking');
        onTranscript?.({ role: 'user', text });
        transcriptBufferRef.current.push({ role: 'user', text });
      }
    },
    [onTranscript, executeToolCall, processAudioQueue, startAudioCapture],
  );

  const connect = useCallback(async () => {
    if (!enabled) {
      return;
    }
    // A connect while another is still going releases what the earlier one holds and makes its late steps stale.
    cleanup();
    const attempt = beginAttempt();
    setState('connecting');
    setInterimText('');
    setResponseText('');
    transcriptBufferRef.current = [];
    audioQueueRef.current = [];

    try {
      const tokenResp = await apiRequest<GeminiLiveTokenResponse>('/voice/gemini-live-token', {
        method: 'POST',
        body: JSON.stringify(withSessionTimezone({ agent_id: agentId, model })),
      });
      if (!attempt.isCurrent()) {
        return;
      }

      if (!tokenResp.ws_url) {
        throw new Error('Failed to get Gemini Live token');
      }

      const audioCtx = new AudioContext({ sampleRate: AUDIO_SAMPLE_RATE_OUTPUT });
      audioCtxRef.current = audioCtx;

      const media = await navigator.mediaDevices.getUserMedia({
        audio: { sampleRate: AUDIO_SAMPLE_RATE_INPUT, channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      if (!attempt.isCurrent()) {
        // The hang-up already closed the audio context; the microphone arrived after it.
        media.getTracks().forEach((t) => t.stop());
        return;
      }
      mediaRef.current = media;

      const ws = new WebSocket(tokenResp.ws_url);
      wsRef.current = ws;

      const connectTimeout = setTimeout(() => {
        if (attempt.isCurrent() && ws.readyState !== WebSocket.OPEN) {
          cleanup();
          setState('idle');
          onFallback?.();
        }
      }, CONNECT_TIMEOUT_MS);

      ws.addEventListener('open', () => {
        clearTimeout(connectTimeout);
        if (!attempt.isCurrent()) {
          return;
        }
        const setupPayload: Record<string, unknown> = {
          model: `models/${tokenResp.model}`,
          generationConfig: {
            responseModalities: ['AUDIO'],
            speechConfig: { voiceConfig: { prebuiltVoiceConfig: { voiceName: 'Aoede' } } },
          },
        };
        if (tokenResp.instructions) {
          setupPayload.systemInstruction = { parts: [{ text: tokenResp.instructions }] };
        }
        if (tokenResp.tools && tokenResp.tools.length > 0) {
          setupPayload.tools = [
            {
              functionDeclarations: tokenResp.tools.map((t) => ({
                name: t.name,
                description: t.description,
                parameters: t.parameters,
              })),
            },
          ];
        }
        ws.send(JSON.stringify({ setup: setupPayload }));
      });

      ws.addEventListener('message', (event) => {
        if (!attempt.isCurrent()) {
          return;
        }
        void handleServerMessage(event.data);
      });

      ws.addEventListener('close', () => {
        if (attempt.isCurrent()) {
          setState('idle');
        }
      });

      ws.addEventListener('error', () => {
        if (attempt.isCurrent()) {
          cleanup();
          setState('idle');
          onError?.('Gemini Live WebSocket error');
          onFallback?.();
        }
      });
    } catch (err) {
      // A step of an attempt the user already left (a prompt answered after the hang-up) failing is not news to
      // anyone: the session is over and nothing is left to fall back from.
      if (!attempt.isCurrent()) {
        return;
      }
      cleanup();
      setState('idle');
      onError?.(err instanceof Error ? err.message : String(err));
      onFallback?.();
    }
  }, [enabled, agentId, model, cleanup, beginAttempt, onError, onFallback, handleServerMessage]);

  const disconnect = useCallback(() => {
    cleanup();
    void persistTranscript();
    setState('idle');
  }, [cleanup, persistTranscript]);

  useEffect(() => {
    return () => {
      cleanup();
    };
  }, [cleanup]);

  return { state, connect, disconnect, interimText, responseText };
}
