/**
 * [INPUT]
 * - ./speechInputPlatform::getBrowserSpeechRecognition, CaptureUnavailableError (POS: the browser's recogniser, and the error for a browser without one)
 * - Browser Web Speech API
 *
 * [OUTPUT]
 * - startBrowserRecognition: starts continuous recognition with the browser's own recogniser and reports the final words once it ends
 * - BrowserRecognitionCallbacks: what the session reports back
 *
 * [POS]
 * Speech input through the browser's recogniser, which needs no backend and no microphone stream. It keeps no recording state; the caller decides what each report means.
 */

import { CaptureUnavailableError, getBrowserSpeechRecognition } from './speechInputPlatform';

export interface BrowserRecognitionCallbacks {
  /** The recogniser exists; reported before it starts, so a start that fails can still abort it. */
  onRecognition: (recognition: SpeechRecognition) => void;
  /** Recognition has ended; `text` is the final words it heard, trimmed, or '' when it heard none. */
  onEnd: (text: string) => void;
  /** Recognition failed; `error` is the browser's error code, or null for the two endings that are not failures (aborted, no speech). */
  onError: (error: string | null) => void;
}

export function startBrowserRecognition({ onRecognition, onEnd, onError }: BrowserRecognitionCallbacks): void {
  const SRConstructor = getBrowserSpeechRecognition();
  if (!SRConstructor) {
    throw new CaptureUnavailableError('Browser speech recognition not supported');
  }

  const recognition = new SRConstructor();
  onRecognition(recognition);
  recognition.continuous = true;
  recognition.interimResults = false;
  recognition.lang = navigator.language || 'zh-CN';

  let finalText = '';

  recognition.onresult = (event: SpeechRecognitionEvent) => {
    for (let i = event.resultIndex; i < event.results.length; i++) {
      if (event.results[i].isFinal) {
        finalText += event.results[i][0].transcript;
      }
    }
  };

  recognition.onend = () => {
    onEnd(finalText.trim());
  };

  recognition.onerror = (event: SpeechRecognitionErrorEvent) => {
    onError(event.error !== 'aborted' && event.error !== 'no-speech' ? event.error : null);
  };

  recognition.start();
}
