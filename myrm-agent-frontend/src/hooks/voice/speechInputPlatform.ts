/**
 * [INPUT]
 * - Browser MediaRecorder, Web Speech API and Web Audio
 *
 * [OUTPUT]
 * - getSupportedMimeType: the first recording format this browser's MediaRecorder accepts, or '' when it has none
 * - getBrowserSpeechRecognition: the browser's SpeechRecognition constructor (standard or webkit-prefixed), or null
 * - CaptureUnavailableError: the browser has nothing to capture speech with
 * - playTone: the short tone that marks a start, a stop or a refusal
 *
 * [POS]
 * What the browser can do for speech input, and the feedback tone, apart from any recording state.
 */

const PREFERRED_MIME_TYPES = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'];

export function getSupportedMimeType(): string {
  if (typeof MediaRecorder === 'undefined') {
    return '';
  }
  for (const mime of PREFERRED_MIME_TYPES) {
    if (MediaRecorder.isTypeSupported(mime)) {
      return mime;
    }
  }
  return '';
}

export function getBrowserSpeechRecognition(): typeof SpeechRecognition | null {
  if (typeof window === 'undefined') {
    return null;
  }
  return (window.SpeechRecognition ?? window.webkitSpeechRecognition ?? null) as typeof SpeechRecognition | null;
}

/** The browser has nothing to capture speech with; a start that hits this ends where it began, in `idle`. */
export class CaptureUnavailableError extends Error {}

export function playTone(frequency: number, endFrequency: number, duration: number) {
  try {
    const ctx = new AudioContext();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.frequency.setValueAtTime(frequency, ctx.currentTime);
    osc.frequency.linearRampToValueAtTime(endFrequency, ctx.currentTime + duration / 1000);
    gain.gain.setValueAtTime(0.15, ctx.currentTime);
    gain.gain.linearRampToValueAtTime(0, ctx.currentTime + duration / 1000);
    osc.start();
    osc.stop(ctx.currentTime + duration / 1000);
    osc.onended = () => ctx.close();
  } catch {
    /* audio context unavailable */
  }
}
