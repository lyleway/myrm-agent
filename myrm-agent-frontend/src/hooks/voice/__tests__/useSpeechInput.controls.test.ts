import { act } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  MockAudioContext,
  MockSpeechRecognition,
  apiRequest,
  audioBlob,
  begin,
  ensureBackendReady,
  finish,
  getUserMedia,
  installBrowserDoubles,
  isBackendReady,
  lastRecognition,
  lastRecorder,
  renderSpeech,
  toastError,
  trackStop,
} from './speechInputKit';

beforeEach(installBrowserDoubles);

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function useFakeClock(): void {
  vi.useFakeTimers({
    toFake: [
      'setInterval',
      'clearInterval',
      'setTimeout',
      'clearTimeout',
      'Date',
      'requestAnimationFrame',
      'cancelAnimationFrame',
    ],
  });
}

async function elapse(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe('useSpeechInput start and stop', () => {
  it('ignores a start while a recording is already running', async () => {
    const { result } = renderSpeech({ sttBackend: 'server' });

    await begin(result);
    await begin(result);

    expect(getUserMedia).toHaveBeenCalledTimes(1);
    expect(result.current.state).toBe('recording');
  });

  it('reports a refused microphone and goes back to idle', async () => {
    getUserMedia.mockRejectedValue(new DOMException('denied', 'NotAllowedError'));
    const { result, onError } = renderSpeech({ sttBackend: 'server' });

    await begin(result);

    expect(onError).toHaveBeenCalledWith('Microphone access denied');
    expect(result.current.state).toBe('idle');
  });

  it('rejects a recording shorter than the minimum and releases the microphone', async () => {
    const { result, onError } = renderSpeech({ sttBackend: 'server', minDuration: 60_000 });
    await begin(result);

    await finish(result);

    expect(onError).toHaveBeenCalledWith('tooShort');
    expect(trackStop).toHaveBeenCalled();
    expect(lastRecorder().stop).not.toHaveBeenCalled();
    expect(result.current.state).toBe('idle');
  });

  it('counts the seconds and stops by itself at the maximum duration', async () => {
    useFakeClock();
    const { result } = renderSpeech({ sttBackend: 'server', maxDuration: 2 });
    await begin(result);

    await elapse(1000);
    expect(result.current.elapsed).toBe(1);
    await elapse(1200);

    expect(lastRecorder().stop).toHaveBeenCalledTimes(1);
    expect(result.current.state).toBe('idle');
  });

  it('toggles between starting and stopping, and ignores a toggle while the upload is transcribing', async () => {
    let answer: (value: unknown) => void = () => {};
    apiRequest.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const { result } = renderSpeech({ sttBackend: 'server' });

    await act(async () => result.current.toggle());
    expect(result.current.state).toBe('recording');
    lastRecorder().emit(audioBlob(2000));
    await act(async () => result.current.toggle());
    expect(result.current.state).toBe('transcribing');
    await act(async () => result.current.toggle());

    expect([getUserMedia.mock.calls.length, apiRequest.mock.calls.length]).toEqual([1, 1]);
    await act(async () => answer({ text: 'done' }));
    expect(result.current.state).toBe('idle');
  });

  it('starts on pointer down and stops on pointer up in push-to-talk mode only', async () => {
    const pushToTalk = renderSpeech({ sttBackend: 'server', mode: 'push-to-talk' });
    await act(async () => pushToTalk.result.current.onPointerDown());
    expect(pushToTalk.result.current.state).toBe('recording');
    await act(async () => pushToTalk.result.current.onPointerUp());
    expect(lastRecorder().stop).toHaveBeenCalledTimes(1);

    const toggle = renderSpeech({ sttBackend: 'server' });
    await act(async () => {
      toggle.result.current.onPointerDown();
      toggle.result.current.onPointerUp();
    });
    expect(toggle.result.current.state).toBe('idle');
    expect(getUserMedia).toHaveBeenCalledTimes(1);
  });

  it('releases the microphone and the audio graph when the page goes away mid-recording, even if the graph refuses to close', async () => {
    vi.stubGlobal('AudioContext', MockAudioContext);
    const { result, unmount } = renderSpeech({ sttBackend: 'server' });
    await begin(result);
    const [graph] = MockAudioContext.instances;
    graph.close.mockImplementation(() => {
      throw new Error('already closed');
    });

    expect(() => unmount()).not.toThrow();

    expect(trackStop).toHaveBeenCalled();
    expect(graph.close).toHaveBeenCalled();
  });
});

describe('useSpeechInput when the local backend is not ready', () => {
  beforeEach(() => {
    isBackendReady.mockReturnValue(false);
  });

  it('tells the user and records nothing', async () => {
    const { result } = renderSpeech({ sttBackend: 'server' });

    await begin(result);

    expect(toastError).toHaveBeenCalledWith('hostNotReadyTitle', { description: 'hostNotReadyDesc' });
    expect(ensureBackendReady).toHaveBeenCalledTimes(1);
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(result.current.state).toBe('idle');
  });

  it('plays the error tone when sounds are on', async () => {
    vi.stubGlobal('AudioContext', MockAudioContext);
    const { result } = renderSpeech({ sttBackend: 'server', enableSounds: true });

    await begin(result);

    expect(MockAudioContext.tones()).toEqual([300]);
  });

  it('does not hold back browser recognition, which needs no backend', async () => {
    vi.stubGlobal('SpeechRecognition', MockSpeechRecognition);
    const { result } = renderSpeech({ sttBackend: 'browser' });

    await begin(result);

    expect(lastRecognition().start).toHaveBeenCalledTimes(1);
    expect(toastError).not.toHaveBeenCalled();
  });
});

describe('useSpeechInput global push-to-talk events', () => {
  it('answers the start and stop events once, however many inputs listen', async () => {
    const first = renderSpeech({ sttBackend: 'server' });
    renderSpeech({ sttBackend: 'server' });

    const press = new CustomEvent('voice-ptt-start', { cancelable: true });
    await act(async () => {
      window.dispatchEvent(press);
    });
    expect(press.defaultPrevented).toBe(true);
    expect(getUserMedia).toHaveBeenCalledTimes(1);
    expect(first.result.current.state).toBe('recording');

    const release = new CustomEvent('voice-ptt-stop', { cancelable: true });
    await act(async () => {
      window.dispatchEvent(release);
    });
    expect(release.defaultPrevented).toBe(true);
    expect(lastRecorder().stop).toHaveBeenCalledTimes(1);
  });

  it('leaves an event another handler already took, and a release when nothing is recording', async () => {
    const taken = (event: Event) => event.preventDefault();
    window.addEventListener('voice-ptt-start', taken);
    const { result } = renderSpeech({ sttBackend: 'server' });

    const press = new CustomEvent('voice-ptt-start', { cancelable: true });
    const release = new CustomEvent('voice-ptt-stop', { cancelable: true });
    await act(async () => {
      window.dispatchEvent(press);
      window.dispatchEvent(release);
    });
    window.removeEventListener('voice-ptt-start', taken);

    expect(getUserMedia).not.toHaveBeenCalled();
    expect(release.defaultPrevented).toBe(false);
    expect(result.current.state).toBe('idle');
  });
});

describe('useSpeechInput sounds', () => {
  it('plays a rising tone on start and a falling tone on stop when sounds are on', async () => {
    vi.stubGlobal('AudioContext', MockAudioContext);
    const { result } = renderSpeech({ sttBackend: 'server', enableSounds: true });

    await begin(result);
    await finish(result);

    expect(MockAudioContext.tones()).toEqual([440, 880]);
    const [tone] = MockAudioContext.instances.filter((context) => context.oscillator.start.mock.calls.length > 0);
    expect(tone.oscillator.frequency.linearRampToValueAtTime).toHaveBeenCalledWith(880, 0.15);
    tone.oscillator.onended?.();
    expect(tone.close).toHaveBeenCalled();
  });

  it('stays silent, without failing, where no audio graph exists', async () => {
    const { result, onError } = renderSpeech({ sttBackend: 'server', enableSounds: true });

    await begin(result);
    await finish(result);

    expect(onError).not.toHaveBeenCalled();
    expect(result.current.state).toBe('idle');
  });
});

describe('useSpeechInput audio analysis', () => {
  beforeEach(() => {
    vi.stubGlobal('AudioContext', MockAudioContext);
    useFakeClock();
  });

  it('reports the microphone level', async () => {
    MockAudioContext.level = 51;
    const { result } = renderSpeech({ sttBackend: 'server' });
    await begin(result);

    await elapse(100);

    expect(result.current.audioLevel).toBeCloseTo(0.2, 5);
  });

  it('stops by itself after the silence timeout', async () => {
    const { result } = renderSpeech({ sttBackend: 'server', silenceTimeout: 1000, minDuration: 100 });
    await begin(result);

    await elapse(900);
    expect(lastRecorder().stop).not.toHaveBeenCalled();
    await elapse(1500);

    expect(lastRecorder().stop).toHaveBeenCalledTimes(1);
  });

  it('keeps recording while someone is speaking, and stops once they have been quiet for the timeout', async () => {
    const { result } = renderSpeech({ sttBackend: 'server', silenceTimeout: 1000, minDuration: 100 });
    await begin(result);
    await elapse(600);

    MockAudioContext.level = 200;
    await elapse(3000);
    expect(lastRecorder().stop).not.toHaveBeenCalled();

    MockAudioContext.level = 0;
    await elapse(1500);
    expect(lastRecorder().stop).toHaveBeenCalledTimes(1);
  });

  it('treats steady background noise as silence once it has calibrated to it', async () => {
    MockAudioContext.level = 20;
    const { result } = renderSpeech({ sttBackend: 'server', silenceTimeout: 1000, minDuration: 100 });
    await begin(result);

    await elapse(2500);

    expect(lastRecorder().stop).toHaveBeenCalledTimes(1);
  });

  it('never stops on silence before the minimum duration', async () => {
    const { result } = renderSpeech({ sttBackend: 'server', silenceTimeout: 500, minDuration: 5000 });
    await begin(result);

    await elapse(3000);

    expect(lastRecorder().stop).not.toHaveBeenCalled();
    expect(result.current.state).toBe('recording');
  });
});

describe('useSpeechInput isSupported', () => {
  it('is true with a microphone and a recorder', () => {
    expect(renderSpeech().result.current.isSupported).toBe(true);
  });

  it('is true with only browser speech recognition', () => {
    vi.stubGlobal('MediaRecorder', undefined);
    vi.stubGlobal('SpeechRecognition', MockSpeechRecognition);

    expect(renderSpeech().result.current.isSupported).toBe(true);
  });

  it('is false with neither', () => {
    vi.stubGlobal('MediaRecorder', undefined);

    expect(renderSpeech().result.current.isSupported).toBe(false);
  });
});
