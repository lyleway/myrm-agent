import type { CustomModelInfo, DefaultModelConfig, SingleModelSelection } from './providerTypes';

type ModelInfoLookup = (providerId: string, model: string) => CustomModelInfo | undefined;

export type EnabledVisionModelEntry = {
  providerId: string;
  providerName: string;
  model: string;
};

export type VisionSupportState = 'supported' | 'unsupported' | 'unknown';

/**
 * Tri-state vision capability lookup:
 * - `supported`: explicitly known to accept images (`supports_vision === true`)
 * - `unsupported`: explicitly marked text-only (`supports_vision === false`) or no selection
 * - `unknown`: catalog/override has no declared vision flag (`supports_vision === undefined`);
 *   uploads are allowed and rely on runtime MEDIA_REJECTED + VisionFallbackProcessor recovery.
 */
export function getSelectionVisionState(
  selection: SingleModelSelection | null | undefined,
  getModelInfo: ModelInfoLookup,
): VisionSupportState {
  if (!selection) {
    return 'unsupported';
  }
  const flag = getModelInfo(selection.providerId, selection.model)?.supports_vision;
  if (flag === true) {
    return 'supported';
  }
  if (flag === false) {
    return 'unsupported';
  }
  return 'unknown';
}

function selectionSupportsVision(
  selection: SingleModelSelection | null | undefined,
  getModelInfo: ModelInfoLookup,
): boolean {
  return getSelectionVisionState(selection, getModelInfo) === 'supported';
}

function selectionSupportsVideoInput(
  selection: SingleModelSelection | null | undefined,
  getModelInfo: ModelInfoLookup,
): boolean {
  if (!selection) {
    return false;
  }
  return getModelInfo(selection.providerId, selection.model)?.supports_video_input ?? false;
}

/**
 * Whether the configured model stack can handle images via native vision, unknown-model optimistic
 * pass-through (backed by runtime vision fallback), or explicit vision fallback chain.
 * Only blocks when the base model is explicitly marked unsupported (`false`) and no vision fallback supports images.
 */
export function hasConfiguredVisionCapability(
  defaultModelConfig: DefaultModelConfig | undefined,
  getModelInfo: ModelInfoLookup,
): boolean {
  if (!defaultModelConfig) {
    return false;
  }

  const visionSlot = defaultModelConfig.visionFallbackModel;
  if (selectionSupportsVision(visionSlot?.primary, getModelInfo)) {
    return true;
  }
  if (selectionSupportsVision(visionSlot?.fallback, getModelInfo)) {
    return true;
  }
  const baseState = getSelectionVisionState(defaultModelConfig.baseModel?.primary, getModelInfo);
  return baseState === 'supported' || baseState === 'unknown';
}

/** First enabled model with vision support, in provider list order. Skips optional exclude selection. */
export function findRecommendedVisionFallbackSelection(
  enabledModels: EnabledVisionModelEntry[],
  getModelInfo: ModelInfoLookup,
  exclude?: SingleModelSelection | null,
): SingleModelSelection | null {
  for (const entry of enabledModels) {
    if (exclude && exclude.providerId === entry.providerId && exclude.model === entry.model) {
      continue;
    }
    if (getModelInfo(entry.providerId, entry.model)?.supports_vision) {
      return { providerId: entry.providerId, model: entry.model };
    }
  }
  return null;
}

/** Whether to show the one-click vision fallback recommendation control. */
export function shouldOfferVisionFallbackRecommendation(
  defaultModelConfig: DefaultModelConfig | undefined,
  getModelInfo: ModelInfoLookup,
): boolean {
  if (!defaultModelConfig) {
    return false;
  }
  if (defaultModelConfig.visionFallbackModel?.primary) {
    return false;
  }
  return !selectionSupportsVision(defaultModelConfig.baseModel?.primary, getModelInfo);
}

/** Whether video uploads can be analyzed when the base model lacks native video input. */
export function hasVisionFallbackForVideo(
  defaultModelConfig: DefaultModelConfig | undefined,
  getModelInfo: ModelInfoLookup,
): boolean {
  if (!defaultModelConfig) {
    return false;
  }

  const videoSlot = defaultModelConfig.videoFallbackModel;
  if (selectionSupportsVideoInput(videoSlot?.primary, getModelInfo)) {
    return true;
  }
  if (selectionSupportsVideoInput(videoSlot?.fallback, getModelInfo)) {
    return true;
  }

  const visionSlot = defaultModelConfig.visionFallbackModel;
  return (
    selectionSupportsVision(visionSlot?.primary, getModelInfo) ||
    selectionSupportsVision(visionSlot?.fallback, getModelInfo)
  );
}
