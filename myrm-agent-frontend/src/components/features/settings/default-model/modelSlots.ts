import { DEFAULT_MODEL_SLOT_MAP } from '@/store/config/defaultModelSlots';
import type { DefaultModelConfig, SingleModelSelection } from '@/store/config/providerTypes';
import useProviderStore from '@/store/useProviderStore';

type ProviderState = ReturnType<typeof useProviderStore.getState>;
export type SelectionWriter = (selection: SingleModelSelection | null) => void;

interface ModelSlotBinding {
  /** The slot's saved selection; `undefined` when an optional slot was never saved. */
  read: (config: DefaultModelConfig) => SingleModelSelection | null | undefined;
  /** The store action that persists a selection for the slot. */
  write: (state: ProviderState) => SelectionWriter;
}

/** Every model slot of the default-model page, bound via `DEFAULT_MODEL_SLOT_MAP` SSOT to its store writer. */
export const MODEL_SLOTS = {
  base: { read: (c) => DEFAULT_MODEL_SLOT_MAP.baseModel.readSlot(c)?.primary, write: (s) => s.setBaseModel },
  baseFallback: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.baseModel.readSlot(c)?.fallback,
    write: (s) => s.setBaseModelFallback,
  },
  lite: { read: (c) => DEFAULT_MODEL_SLOT_MAP.liteModel.readSlot(c)?.primary, write: (s) => s.setLiteModel },
  liteFallback: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.liteModel.readSlot(c)?.fallback,
    write: (s) => s.setLiteModelFallback,
  },
  routingLight: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.routingLightModel.readSlot(c)?.primary,
    write: (s) => s.setRoutingLightModel,
  },
  routingLightFallback: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.routingLightModel.readSlot(c)?.fallback,
    write: (s) => s.setRoutingLightModelFallback,
  },
  routingReasoning: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.routingReasoningModel.readSlot(c)?.primary,
    write: (s) => s.setRoutingReasoningModel,
  },
  routingReasoningFallback: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.routingReasoningModel.readSlot(c)?.fallback,
    write: (s) => s.setRoutingReasoningModelFallback,
  },
  vision: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.visionFallbackModel.readSlot(c)?.primary,
    write: (s) => s.setVisionFallbackModel,
  },
  visionFallback: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.visionFallbackModel.readSlot(c)?.fallback,
    write: (s) => s.setVisionFallbackModelFallback,
  },
  video: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.videoFallbackModel.readSlot(c)?.primary,
    write: (s) => s.setVideoFallbackModel,
  },
  videoFallback: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.videoFallbackModel.readSlot(c)?.fallback,
    write: (s) => s.setVideoFallbackModelFallback,
  },
  code: { read: (c) => DEFAULT_MODEL_SLOT_MAP.codeModel.readSlot(c)?.primary, write: (s) => s.setCodeModel },
  codeFallback: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.codeModel.readSlot(c)?.fallback,
    write: (s) => s.setCodeModelFallback,
  },
  longDoc: { read: (c) => DEFAULT_MODEL_SLOT_MAP.longDocModel.readSlot(c)?.primary, write: (s) => s.setLongDocModel },
  longDocFallback: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.longDocModel.readSlot(c)?.fallback,
    write: (s) => s.setLongDocModelFallback,
  },
  backgroundEvolution: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.backgroundEvolutionModel.readSlot(c)?.primary,
    write: (s) => s.setBackgroundEvolutionModel,
  },
  backgroundEvolutionFallback: {
    read: (c) => DEFAULT_MODEL_SLOT_MAP.backgroundEvolutionModel.readSlot(c)?.fallback,
    write: (s) => s.setBackgroundEvolutionModelFallback,
  },
} as const satisfies Record<string, ModelSlotBinding>;

export type ModelSlotId = keyof typeof MODEL_SLOTS;

/** The slot's current selection and the action that replaces it. */
export function useModelSlot(slot: ModelSlotId): readonly [SingleModelSelection | null, SelectionWriter] {
  const selection = useProviderStore((state) => MODEL_SLOTS[slot].read(state.defaultModelConfig) ?? null);
  const select = useProviderStore((state) => MODEL_SLOTS[slot].write(state));
  return [selection, select];
}
