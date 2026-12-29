/**
 * [INPUT]
 * ./providerTypes::DefaultModelConfig, ModelSlot, RoutingConfig, SingleModelSelection (POS: default-model slot shapes)
 *
 * [OUTPUT]
 * updateSlotPrimary / updateSlotFallback / updateOptionalSlotPrimary / updateOptionalSlotFallback: pure slot updaters
 * clearProviderFromDefaultConfig / clearModelFromDefaultConfig: pure cleanup helpers when a provider or model is removed
 * buildDefaultModelConfigActions: Zustand action slice for DefaultModelConfig setters
 *
 * [POS]
 * Pure state-transition helpers for DefaultModelConfig slots, extracted from useProviderStore to keep the store
 * focused and within the 400-line maintainability target.
 */

import { clearMatchingFromDefaultConfig } from './defaultModelSlots';
import type { DefaultModelConfig, ModelSlot, RoutingConfig, SingleModelSelection } from './providerTypes';

const EMPTY_SLOT: ModelSlot = { primary: null, fallback: null };

function updateOptionalSlotPrimary(
  existing: ModelSlot | null | undefined,
  selection: SingleModelSelection | null,
): ModelSlot | null {
  if (selection) {
    return { primary: selection, fallback: existing?.fallback ?? null };
  }
  return existing?.fallback ? { primary: null, fallback: existing.fallback } : null;
}

function updateOptionalSlotFallback(
  existing: ModelSlot | null | undefined,
  selection: SingleModelSelection | null,
): ModelSlot | null {
  if (selection || existing?.primary) {
    return { primary: existing?.primary ?? null, fallback: selection };
  }
  return null;
}

/** Clear all slots (including routing sub-slots and fallbacks[]) referencing `providerId`. */
export function clearProviderFromDefaultConfig(config: DefaultModelConfig, providerId: string): DefaultModelConfig {
  return clearMatchingFromDefaultConfig(config, (s) => s?.providerId === providerId);
}

/** Clear all slots (including routing sub-slots and fallbacks[]) referencing `(providerId, model)`. */
export function clearModelFromDefaultConfig(
  config: DefaultModelConfig,
  providerId: string,
  model: string,
): DefaultModelConfig {
  return clearMatchingFromDefaultConfig(config, (s) => s?.providerId === providerId && s?.model === model);
}

function updateRoutingConfig(
  current: DefaultModelConfig,
  updater: (existing: RoutingConfig | null) => RoutingConfig,
): DefaultModelConfig {
  return {
    ...current,
    routingConfig: updater(current.routingConfig),
  };
}

export interface DefaultModelSlotActions {
  setDefaultModelConfig: (config: DefaultModelConfig) => void;
  setBaseModel: (selection: SingleModelSelection | null) => void;
  setBaseModelFallback: (selection: SingleModelSelection | null) => void;
  setLiteModel: (selection: SingleModelSelection | null) => void;
  setLiteModelFallback: (selection: SingleModelSelection | null) => void;
  setBaseModelTemperature: (temperature: number) => void;
  setBaseModelKwargs: (kwargs: Record<string, unknown>) => void;
  setLiteModelKwargs: (kwargs: Record<string, unknown>) => void;
  setFastModeModel: (selection: SingleModelSelection | null) => void;
  setRoutingEnabled: (enabled: boolean) => void;
  setRoutingLightModel: (selection: SingleModelSelection | null) => void;
  setRoutingLightModelFallback: (selection: SingleModelSelection | null) => void;
  setRoutingReasoningModel: (selection: SingleModelSelection | null) => void;
  setRoutingReasoningModelFallback: (selection: SingleModelSelection | null) => void;
  setAutoMoaReasoning: (enabled: boolean) => void;
  setVisionFallbackModel: (selection: SingleModelSelection | null) => void;
  setVisionFallbackModelFallback: (selection: SingleModelSelection | null) => void;
  setVideoFallbackModel: (selection: SingleModelSelection | null) => void;
  setVideoFallbackModelFallback: (selection: SingleModelSelection | null) => void;
  setCodeModel: (selection: SingleModelSelection | null) => void;
  setCodeModelFallback: (selection: SingleModelSelection | null) => void;
  setLongDocModel: (selection: SingleModelSelection | null) => void;
  setLongDocModelFallback: (selection: SingleModelSelection | null) => void;
  setBackgroundEvolutionModel: (selection: SingleModelSelection | null) => void;
  setBackgroundEvolutionModelFallback: (selection: SingleModelSelection | null) => void;
}

export function buildDefaultModelConfigActions(
  getConfig: () => DefaultModelConfig,
  commitConfig: (next: DefaultModelConfig) => void,
): DefaultModelSlotActions {
  const apply = (updater: (current: DefaultModelConfig) => DefaultModelConfig) => {
    commitConfig(updater(getConfig()));
  };

  return {
    setDefaultModelConfig: (config) => commitConfig(config),
    setBaseModel: (selection) => apply((c) => ({ ...c, baseModel: { ...c.baseModel, primary: selection } })),
    setBaseModelFallback: (selection) => apply((c) => ({ ...c, baseModel: { ...c.baseModel, fallback: selection } })),
    setLiteModel: (selection) => apply((c) => ({ ...c, liteModel: { ...c.liteModel, primary: selection } })),
    setLiteModelFallback: (selection) => apply((c) => ({ ...c, liteModel: { ...c.liteModel, fallback: selection } })),
    setBaseModelTemperature: (temperature) => apply((c) => ({ ...c, baseModel: { ...c.baseModel, temperature } })),
    setBaseModelKwargs: (kwargs) => apply((c) => ({ ...c, baseModel: { ...c.baseModel, modelKwargs: kwargs } })),
    setLiteModelKwargs: (kwargs) => apply((c) => ({ ...c, liteModel: { ...c.liteModel, modelKwargs: kwargs } })),
    setFastModeModel: (selection) =>
      apply((c) => ({
        ...c,
        fastModeModel: selection
          ? {
              primary: selection,
              fallback: null,
              temperature: c.baseModel.temperature,
              modelKwargs: c.baseModel.modelKwargs,
            }
          : null,
      })),
    setRoutingEnabled: (enabled) =>
      apply((c) =>
        updateRoutingConfig(c, (existing) => ({
          enabled,
          lightModel: existing?.lightModel ?? EMPTY_SLOT,
          reasoningModel: existing?.reasoningModel ?? EMPTY_SLOT,
        })),
      ),
    setRoutingLightModel: (selection) =>
      apply((c) =>
        updateRoutingConfig(c, (existing) => ({
          enabled: existing?.enabled ?? false,
          lightModel: { ...(existing?.lightModel ?? EMPTY_SLOT), primary: selection },
          reasoningModel: existing?.reasoningModel ?? EMPTY_SLOT,
        })),
      ),
    setRoutingLightModelFallback: (selection) =>
      apply((c) =>
        updateRoutingConfig(c, (existing) => ({
          enabled: existing?.enabled ?? false,
          lightModel: { ...(existing?.lightModel ?? EMPTY_SLOT), fallback: selection },
          reasoningModel: existing?.reasoningModel ?? EMPTY_SLOT,
        })),
      ),
    setRoutingReasoningModel: (selection) =>
      apply((c) =>
        updateRoutingConfig(c, (existing) => ({
          enabled: existing?.enabled ?? false,
          lightModel: existing?.lightModel ?? EMPTY_SLOT,
          reasoningModel: { ...(existing?.reasoningModel ?? EMPTY_SLOT), primary: selection },
        })),
      ),
    setRoutingReasoningModelFallback: (selection) =>
      apply((c) =>
        updateRoutingConfig(c, (existing) => ({
          enabled: existing?.enabled ?? false,
          lightModel: existing?.lightModel ?? EMPTY_SLOT,
          reasoningModel: { ...(existing?.reasoningModel ?? EMPTY_SLOT), fallback: selection },
          autoMoaReasoning: existing?.autoMoaReasoning,
          autoMoaPresetId: existing?.autoMoaPresetId,
        })),
      ),
    setAutoMoaReasoning: (enabled) =>
      apply((c) =>
        updateRoutingConfig(c, (existing) => ({
          enabled: existing?.enabled ?? false,
          lightModel: existing?.lightModel ?? EMPTY_SLOT,
          reasoningModel: existing?.reasoningModel ?? EMPTY_SLOT,
          autoMoaReasoning: enabled,
          autoMoaPresetId: existing?.autoMoaPresetId,
        })),
      ),
    setVisionFallbackModel: (selection) =>
      apply((c) => ({ ...c, visionFallbackModel: updateOptionalSlotPrimary(c.visionFallbackModel, selection) })),
    setVisionFallbackModelFallback: (selection) =>
      apply((c) => ({ ...c, visionFallbackModel: updateOptionalSlotFallback(c.visionFallbackModel, selection) })),
    setVideoFallbackModel: (selection) =>
      apply((c) => ({ ...c, videoFallbackModel: updateOptionalSlotPrimary(c.videoFallbackModel, selection) })),
    setVideoFallbackModelFallback: (selection) =>
      apply((c) => ({ ...c, videoFallbackModel: updateOptionalSlotFallback(c.videoFallbackModel, selection) })),
    setCodeModel: (selection) => apply((c) => ({ ...c, codeModel: updateOptionalSlotPrimary(c.codeModel, selection) })),
    setCodeModelFallback: (selection) =>
      apply((c) => ({ ...c, codeModel: updateOptionalSlotFallback(c.codeModel, selection) })),
    setLongDocModel: (selection) =>
      apply((c) => ({ ...c, longDocModel: updateOptionalSlotPrimary(c.longDocModel, selection) })),
    setLongDocModelFallback: (selection) =>
      apply((c) => ({ ...c, longDocModel: updateOptionalSlotFallback(c.longDocModel, selection) })),
    setBackgroundEvolutionModel: (selection) =>
      apply((c) => ({
        ...c,
        backgroundEvolutionModel: updateOptionalSlotPrimary(c.backgroundEvolutionModel, selection),
      })),
    setBackgroundEvolutionModelFallback: (selection) =>
      apply((c) => ({
        ...c,
        backgroundEvolutionModel: updateOptionalSlotFallback(c.backgroundEvolutionModel, selection),
      })),
  };
}
