import { act } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  MockMediaRecorder,
  MockWebSocket,
  audioBlob,
  begin,
  finish,
  getUserMedia,
  installBrowserDoubles,
  lastRecorder,
  lastSocket,
  mintVoiceTicket,
  renderSpeech,
  toastError,
  trackStop,
} from './speechInputKit';

const SOCKET = 'ws://127.0.0.1:8080/ws/stt/stream';

beforeEach(installBrowserDoubles);

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('useSpeechInput streaming socket', () => {
  it('shows bilingual toast keys when the socket reports local-stt missing', async () => {
    const { result, onError } = renderSpeech();
    await begin(result);

    await act(async () =>
      lastSocket().say({ type: 'error', message: 'Install local-stt (uv sync --extra local-stt)' }),
    );

    expect(toastError).toHaveBeenCalledWith('localSttUnavailableTitle', { description: 'localSttUnavailableDesc' });
    expect(onError).not.toHaveBeenCalled();
  });

  it('opens the socket with the voice ticket traded for while the microphone prompt was open', async () => {
    mintVoiceTicket.mockResolvedValue('ticket-1');
    const { result } = renderSpeech();

    await begin(result);

    expect(lastSocket().url).toBe(`${SOCKET}?ticket=ticket-1`);
    expect(mintVoiceTicket.mock.invocationCallOrder[0]).toBeLessThan(getUserMedia.mock.invocationCallOrder[0]);
  });

  it('opens the socket without a ticket when the page holds none to trade', async () => {
    const { result } = renderSpeech();

    await begin(result);

    expect(lastSocket().url).toBe(SOCKET);
  });

  it('trades for no ticket when it records for batch transcription', async () => {
    const { result } = renderSpeech({ sttBackend: 'server' });

    await begin(result);

    expect(mintVoiceTicket).not.toHaveBeenCalled();
    expect(MockWebSocket.instances).toHaveLength(0);
  });

  it('greets the socket with its key terms, streams the recording, and says goodbye when the recorder stops', async () => {
    const { result } = renderSpeech({ keyterms: ['Myrm', 'Cursor'] });
    await begin(result);

    const socket = lastSocket();
    const recorder = lastRecorder();
    expect(socket.send).toHaveBeenNthCalledWith(1, JSON.stringify({ keyterms: ['Myrm', 'Cursor'] }));
    expect(recorder.options).toEqual({ mimeType: 'audio/webm;codecs=opus', audioBitsPerSecond: 64000 });
    expect(recorder.start).toHaveBeenCalledWith(100);

    const chunk = audioBlob(32);
    recorder.emit(chunk);
    recorder.emit(audioBlob(0));
    expect(socket.send).toHaveBeenCalledTimes(2);
    expect(socket.send).toHaveBeenLastCalledWith(chunk);

    await finish(result);

    expect(socket.send).toHaveBeenLastCalledWith(JSON.stringify({ action: 'close' }));
  });

  it('sends nothing more once the socket has left the open state', async () => {
    const { result } = renderSpeech();
    await begin(result);
    const socket = lastSocket();
    socket.readyState = 3;

    lastRecorder().emit(audioBlob(32));
    await finish(result);

    expect(socket.send).toHaveBeenCalledTimes(1);
  });

  it('tells the user and lets go of the microphone when the browser records no audio format', async () => {
    MockMediaRecorder.supports = () => false;
    const { result, onError } = renderSpeech();

    await begin(result);

    expect(onError).toHaveBeenCalledWith('Browser does not support audio recording');
    expect(trackStop).toHaveBeenCalled();
    expect(MockWebSocket.instances).toHaveLength(0);
    expect(result.current.state).toBe('idle');
  });

  it('shows interim text while the server hears, then hands over the final transcript', async () => {
    const { result, onTranscript, onInterimTranscript } = renderSpeech();
    await begin(result);

    await act(async () => lastSocket().say({ type: 'transcript', text: 'hel', is_final: false }));
    expect(result.current.interimText).toBe('hel');
    expect(onInterimTranscript).toHaveBeenCalledWith('hel');

    await act(async () => lastSocket().say({ type: 'transcript', text: 'hello', is_final: true }));
    expect(onTranscript).toHaveBeenCalledWith('hello');
    expect(result.current.interimText).toBe('');
  });

  it('ignores an empty transcript and a message that is not JSON', async () => {
    const { result, onTranscript, onInterimTranscript, onError } = renderSpeech();
    await begin(result);

    await act(async () => lastSocket().say({ type: 'transcript', text: '', is_final: true }));
    await act(async () => lastSocket().say('not json'));

    expect([onTranscript, onInterimTranscript, onError].map((callback) => callback.mock.calls.length)).toEqual([
      0, 0, 0,
    ]);
  });

  it('reports a server error with its own words, or a generic one without', async () => {
    const { result, onError } = renderSpeech();
    await begin(result);

    await act(async () => lastSocket().say({ type: 'error', message: 'quota exceeded' }));
    await act(async () => lastSocket().say({ type: 'error' }));

    expect(onError.mock.calls).toEqual([['quota exceeded'], ['STT error']]);
  });

  it('reports a connection failure', async () => {
    const { result, onError } = renderSpeech();
    await begin(result);

    await act(async () => lastSocket().onerror?.());

    expect(onError).toHaveBeenCalledWith('STT streaming connection failed');
  });

  it('records for batch transcription from then on when the server says it cannot stream', async () => {
    const { result } = renderSpeech();
    await begin(result);
    await act(async () => lastSocket().say({ type: 'info', fallback: 'batch' }));
    await finish(result);
    await act(async () => lastSocket().onclose?.({ code: 1000 }));
    expect(result.current.state).toBe('idle');

    await begin(result);

    expect(MockWebSocket.instances).toHaveLength(1);
    expect(lastRecorder().options).toEqual({ mimeType: 'audio/webm;codecs=opus' });
  });

  it('lets go of the microphone, and records for batch transcription next, after the socket drops abnormally', async () => {
    const { result } = renderSpeech();
    await begin(result);
    const socket = lastSocket();
    socket.readyState = 3;

    await act(async () => socket.onclose?.({ code: 1006 }));

    expect(lastRecorder().stop).toHaveBeenCalled();
    expect(trackStop).toHaveBeenCalled();
    expect(result.current.state).toBe('idle');
    await begin(result);
    expect(MockWebSocket.instances).toHaveLength(1);
  });

  it('streams again for the next recording after the socket closes normally', async () => {
    const { result } = renderSpeech();
    await begin(result);
    const socket = lastSocket();
    socket.readyState = 3;

    await act(async () => socket.onclose?.({ code: 1000 }));
    await begin(result);

    expect(MockWebSocket.instances).toHaveLength(2);
  });

  it('tolerates a socket that refuses to close when the page goes away', async () => {
    const { result, unmount } = renderSpeech();
    await begin(result);
    lastSocket().close.mockImplementation(() => {
      throw new Error('already closed');
    });

    expect(() => unmount()).not.toThrow();
    expect(trackStop).toHaveBeenCalled();
  });
});
