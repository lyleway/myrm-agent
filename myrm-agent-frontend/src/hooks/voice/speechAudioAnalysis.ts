/**
 * [INPUT]
 * - Browser Web Audio (AudioContext, AnalyserNode) and requestAnimationFrame
 *
 * [OUTPUT]
 * - startAudioAnalysis: measures the microphone level every frame and reports sustained silence, against a threshold calibrated to the room's noise
 * - AudioAnalysisOptions / AudioAnalysis: what the caller supplies, and the handle that ends the analysis
 *
 * [POS]
 * The level meter and silence detector behind speech input; it keeps no recording state of its own, the caller says how old the recording is and whether it is still running.
 */

/** The first stretch of a recording is only listened to, to learn how loud the room is. */
const CALIBRATION_MS = 500;
const CALIBRATION_MARGIN = 2.5;

export interface AudioAnalysisOptions {
  /** The quietest level that still counts as speech; raised to the measured background noise when that is louder. */
  silenceThreshold: number;
  /** How long the level must stay under the threshold before `onSilence` fires, in ms. */
  silenceTimeout: number;
  /** `onSilence` never fires while the recording is younger than this, in ms. */
  minDuration: number;
  onLevel: (level: number) => void;
  /** Age of the current recording, in ms. */
  recordingAgeMs: () => number;
  isRecording: () => boolean;
  onSilence: () => void;
}

export interface AudioAnalysis {
  /** Stops measuring and releases the audio graph; a graph that refuses to close is ignored. */
  stop: () => void;
}

export function startAudioAnalysis(
  stream: MediaStream,
  {
    silenceThreshold,
    silenceTimeout,
    minDuration,
    onLevel,
    recordingAgeMs,
    isRecording,
    onSilence,
  }: AudioAnalysisOptions,
): AudioAnalysis {
  let ctx: AudioContext | null = null;
  let frame = 0;
  let stopped = false;

  const stop = () => {
    stopped = true;
    if (frame) {
      cancelAnimationFrame(frame);
      frame = 0;
    }
    if (ctx) {
      try {
        ctx.close();
      } catch {
        /* ignore */
      }
      ctx = null;
    }
  };

  try {
    ctx = new AudioContext();
    const source = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 256;
    analyser.smoothingTimeConstant = 0.3;
    source.connect(analyser);

    const dataArray = new Uint8Array(analyser.frequencyBinCount);
    const calibrationStart = Date.now();
    let calibrationSamples: number[] = [];
    let calibrated = false;
    let threshold = silenceThreshold;
    let silenceStart = 0;

    const tick = () => {
      if (stopped) {
        return;
      }
      analyser.getByteFrequencyData(dataArray);

      let sum = 0;
      for (let i = 0; i < dataArray.length; i++) {
        sum += dataArray[i] * dataArray[i];
      }
      const rms = Math.sqrt(sum / dataArray.length) / 255;
      onLevel(rms);

      if (!calibrated && Date.now() - calibrationStart < CALIBRATION_MS) {
        calibrationSamples.push(rms);
        frame = requestAnimationFrame(tick);
        return;
      }

      if (!calibrated) {
        calibrated = true;
        if (calibrationSamples.length > 0) {
          const avgNoise = calibrationSamples.reduce((a, b) => a + b, 0) / calibrationSamples.length;
          threshold = Math.max(silenceThreshold, avgNoise * CALIBRATION_MARGIN);
        }
        calibrationSamples = [];
      }

      if (rms < threshold) {
        if (!silenceStart) {
          silenceStart = Date.now();
        } else if (Date.now() - silenceStart > silenceTimeout) {
          if (recordingAgeMs() > minDuration && isRecording()) {
            onSilence();
            return;
          }
        }
      } else {
        silenceStart = 0;
      }

      frame = requestAnimationFrame(tick);
    };

    frame = requestAnimationFrame(tick);
  } catch {
    /* AudioContext unavailable */
  }

  return { stop };
}
