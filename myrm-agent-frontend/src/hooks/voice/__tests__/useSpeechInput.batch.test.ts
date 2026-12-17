import { act, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/lib/api-error';
import {
  MockMediaRecorder,
  MockSpeechRecognition,
  apiRequest,
  audioBlob,
  begin,
  finish,
  getUserMedia,
  heard,
  installBrowserDoubles,
  lastRecognition,
  lastRecorder,
  renderSpeech,
  toastError,
  trackStop,
} from './speechInputKit';

beforeEach(installBrowserDoubles);

afterEach(() => {
  vi.unstubAllGlobals();
});

type Speech = ReturnType<typeof renderSpeech>;

/** Records `bytes` of audio in batch mode and stops. */
async function recordAndStop(speech: Speech, bytes: number): Promise<void> {
  await begin(speech.result);
  lastRecorder().emit(audioBlob(bytes));
  await finish(speech.result);
}

function uploadedFile(): File {
  const body = apiRequest.mock.calls[0][1]?.body;
  return (body as FormData).get('file') as File;
}

describe('useSpeechInput batch transcription', () => {
  it('uploads the recording and hands over what the server heard', async () => {
    apiRequest.mockResolvedValue({ text: 'hello world', language: 'en', duration: 1.2 });
    const speech = renderSpeech({ sttBackend: 'server' });

    await begin(speech.result);
    const recorder = lastRecorder();
    expect(recorder.options).toEqual({ mimeType: 'audio/webm;codecs=opus' });
    expect(recorder.start).toHaveBeenCalledWith(250);
    recorder.emit(audioBlob(2000));
    recorder.emit(audioBlob(0));
    await finish(speech.result);

    await waitFor(() => expect(speech.onTranscript).toHaveBeenCalledWith('hello world'));
    expect(apiRequest.mock.calls[0][0]).toBe('/stt/transcribe');
    expect(apiRequest.mock.calls[0][1]?.method).toBe('POST');
    expect([uploadedFile().name, uploadedFile().size]).toEqual(['recording.webm', 2000]);
    await waitFor(() => expect(speech.result.current.state).toBe('idle'));
  });

  it.each([
    ['audio/ogg;codecs=opus', 'recording.ogg'],
    ['audio/mp4', 'recording.mp4'],
  ])('names the upload after the format the browser records in (%s)', async (mimeType, fileName) => {
    MockMediaRecorder.supports = (candidate) => candidate === mimeType;
    apiRequest.mockResolvedValue({ text: 'x', language: null, duration: null });

    await recordAndStop(renderSpeech({ sttBackend: 'server' }), 2000);

    await waitFor(() => expect(apiRequest).toHaveBeenCalled());
    expect(uploadedFile().name).toBe(fileName);
  });

  it('drops a recording too short to hold speech without uploading it', async () => {
    const speech = renderSpeech({ sttBackend: 'server' });

    await recordAndStop(speech, 1024);

    expect(apiRequest).not.toHaveBeenCalled();
    expect(speech.result.current.state).toBe('idle');
  });

  it('hands over nothing when the server heard no words', async () => {
    apiRequest.mockResolvedValue({ text: '', language: null, duration: null });
    const speech = renderSpeech({ sttBackend: 'server' });

    await recordAndStop(speech, 2000);

    await waitFor(() => expect(speech.result.current.state).toBe('idle'));
    expect(apiRequest).toHaveBeenCalledTimes(1);
    expect(speech.onTranscript).not.toHaveBeenCalled();
  });

  it('switches to browser recognition for the next recording when the server has no STT configured', async () => {
    vi.stubGlobal('SpeechRecognition', MockSpeechRecognition);
    apiRequest.mockRejectedValue(new ApiError('STT is not configured', 400));
    const speech = renderSpeech({ sttBackend: 'server' });

    await recordAndStop(speech, 2000);
    await waitFor(() =>
      expect(speech.onError).toHaveBeenCalledWith('STT not configured, switching to browser speech recognition'),
    );
    await waitFor(() => expect(speech.result.current.state).toBe('idle'));
    await begin(speech.result);

    expect(lastRecognition().start).toHaveBeenCalledTimes(1);
    expect(getUserMedia).toHaveBeenCalledTimes(1);
  });

  it('points to the local STT install when the server cannot run it', async () => {
    apiRequest.mockRejectedValue(new ApiError('local-stt missing', 503));
    const speech = renderSpeech({ sttBackend: 'server' });

    await recordAndStop(speech, 2000);

    await waitFor(() =>
      expect(toastError).toHaveBeenCalledWith('localSttUnavailableTitle', { description: 'localSttUnavailableDesc' }),
    );
    expect(speech.onError).not.toHaveBeenCalled();
  });

  it.each([
    ['a server error', new ApiError('server broke', 500), 'server broke'],
    ['a network error', new Error('network down'), 'network down'],
    ['a rejection that is no error', 'plain rejection', 'Transcription failed'],
  ])('reports a failed upload with its message (%s)', async (_what, failure, message) => {
    apiRequest.mockRejectedValue(failure);
    const speech = renderSpeech({ sttBackend: 'server' });

    await recordAndStop(speech, 2000);

    await waitFor(() => expect(speech.onError).toHaveBeenCalledWith(message));
    await waitFor(() => expect(speech.result.current.state).toBe('idle'));
  });

  it.each([
    [
      'supports no audio format',
      () => {
        MockMediaRecorder.supports = () => false;
      },
    ],
    [
      'has no recorder at all',
      () => {
        vi.stubGlobal('MediaRecorder', undefined);
      },
    ],
  ])('tells the user and lets go of the microphone when the browser %s', async (_cause, breakRecording) => {
    breakRecording();
    const speech = renderSpeech({ sttBackend: 'server' });

    await begin(speech.result);

    expect(speech.onError).toHaveBeenCalledWith('Browser does not support audio recording');
    expect(trackStop).toHaveBeenCalled();
    expect(speech.result.current.state).toBe('idle');
  });
});

describe('useSpeechInput browser recognition', () => {
  beforeEach(() => {
    vi.stubGlobal('SpeechRecognition', MockSpeechRecognition);
  });

  it('listens through the browser recogniser, not the microphone stream, and hands over the final words', async () => {
    const speech = renderSpeech({ sttBackend: 'browser' });
    await begin(speech.result);

    const recognition = lastRecognition();
    expect(recognition).toMatchObject({ continuous: true, interimResults: false, lang: navigator.language });
    expect(recognition.start).toHaveBeenCalledTimes(1);
    expect(getUserMedia).not.toHaveBeenCalled();

    act(() => {
      recognition.onresult?.(
        heard(
          [
            ['skipped ', true],
            ['Hello ', true],
            ['maybe ', false],
            ['world ', true],
          ],
          1,
        ),
      );
    });
    await finish(speech.result);
    expect(recognition.stop).toHaveBeenCalledTimes(1);
    act(() => recognition.onend?.());

    expect(speech.onTranscript).toHaveBeenCalledWith('Hello world');
    expect(speech.result.current.state).toBe('idle');
  });

  it('hands over nothing when the recogniser ends without final words', async () => {
    const speech = renderSpeech({ sttBackend: 'browser' });
    await begin(speech.result);

    act(() => lastRecognition().onend?.());

    expect(speech.onTranscript).not.toHaveBeenCalled();
    expect(speech.result.current.state).toBe('idle');
  });

  it.each(['aborted', 'no-speech'])('stays quiet when the recogniser ends with %s', async (reason) => {
    const speech = renderSpeech({ sttBackend: 'browser' });
    await begin(speech.result);

    act(() => lastRecognition().onerror?.({ error: reason }));

    expect(speech.onError).not.toHaveBeenCalled();
    expect(speech.result.current.state).toBe('idle');
  });

  it('reports any other recogniser error', async () => {
    const speech = renderSpeech({ sttBackend: 'browser' });
    await begin(speech.result);

    act(() => lastRecognition().onerror?.({ error: 'not-allowed' }));

    expect(speech.onError).toHaveBeenCalledWith('Speech recognition error: not-allowed');
    expect(speech.result.current.state).toBe('idle');
  });

  it('uses the webkit-prefixed recogniser where that is all the browser has', async () => {
    vi.stubGlobal('SpeechRecognition', undefined);
    vi.stubGlobal('webkitSpeechRecognition', MockSpeechRecognition);
    const speech = renderSpeech({ sttBackend: 'browser' });

    await begin(speech.result);

    expect(lastRecognition().start).toHaveBeenCalledTimes(1);
  });

  it('tells the user when the browser has no speech recognition', async () => {
    vi.stubGlobal('SpeechRecognition', undefined);
    const speech = renderSpeech({ sttBackend: 'browser' });

    await begin(speech.result);

    expect(speech.onError).toHaveBeenCalledWith('Browser speech recognition not supported');
    expect(speech.result.current.state).toBe('idle');
  });

  it('aborts the recogniser when the page goes away mid-recording, even if it refuses', async () => {
    const speech = renderSpeech({ sttBackend: 'browser' });
    await begin(speech.result);
    const recognition = lastRecognition();
    recognition.abort.mockImplementation(() => {
      throw new Error('not started');
    });

    expect(() => speech.unmount()).not.toThrow();
    expect(recognition.abort).toHaveBeenCalled();
  });
});
