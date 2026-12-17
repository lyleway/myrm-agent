'use client';

/**
 * [INPUT]
 * - ./useSpeechInput::SpeechState (POS: the state vocabulary of the speech input a shortcut drives)
 * - DOM CustomEvent "voice-ptt-start" / "voice-ptt-stop" (global push-to-talk shortcut, bridged by useVoicePttListener)
 *
 * [OUTPUT]
 * - useSpeechPttEvents: starts and stops the given recording on the global push-to-talk events
 *
 * [POS]
 * The receiving end of the global push-to-talk shortcut for one speech input. Several inputs can be mounted at once,
 * so an event another handler already took (`defaultPrevented`) is left alone and only the first input to see it acts.
 */

import { useEffect, type RefObject } from 'react';
import type { SpeechState } from './useSpeechInput';

export function useSpeechPttEvents(
  stateRef: RefObject<SpeechState>,
  startRecording: () => void,
  stopRecording: () => void,
): void {
  useEffect(() => {
    const handlePttStart = (e: Event) => {
      if (stateRef.current === 'idle' && !(e as CustomEvent).defaultPrevented) {
        e.preventDefault();
        startRecording();
      }
    };
    const handlePttStop = (e: Event) => {
      if (stateRef.current === 'recording' && !(e as CustomEvent).defaultPrevented) {
        e.preventDefault();
        stopRecording();
      }
    };

    window.addEventListener('voice-ptt-start', handlePttStart);
    window.addEventListener('voice-ptt-stop', handlePttStop);
    return () => {
      window.removeEventListener('voice-ptt-start', handlePttStart);
      window.removeEventListener('voice-ptt-stop', handlePttStop);
    };
  }, [stateRef, startRecording, stopRecording]);
}
