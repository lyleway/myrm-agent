/**
 * [INPUT]
 * ./providerTypes::DefaultModelConfig, ModelSlot, SingleModelSelection (POS: default-model slot shapes)
 *
 * [OUTPUT]
 * DefaultModelSlotId / DefaultModelSlotSpec / DEFAULT_MODEL_SLOT_SPECS / DEFAULT_MODEL_SLOT_MAP:
 *   Single iterable definition of all 10 DefaultModelConfig slots (including routingConfig sub-slots)
 * clearMatchingFromSlot / clearMatchingFromDefaultConfig: pure zero-residual cleanup across primary, fallback, and fallbacks[]
 * DefaultConfigBinding / listDefaultConfigBindings: read-only enumeration of active default-slot bindings
 *
 * [POS]
 * Pure domain SSOT shared by `providerDefaultModelActions.ts`, `modelSlots.ts`, and `DeleteProviderDialog.tsx`
 * so adding a slot never leaves dangling provider/model references behind.
 */

import type { DefaultModelConfig, ModelSlot, RoutingConfig, SingleModelSelection } from './providerTypes';

export type DefaultModelSlotId =
  | 'baseModel'
  | 'liteModel'
  | 'fastModeModel'
  | 'visionFallbackModel'
  | 'videoFallbackModel'
  | 'codeModel'
  | 'longDocModel'
  | 'backgroundEvolutionModel'
  | 'routingLightModel'
  | 'routingReasoningModel';

export interface DefaultModelSlotSpec {
  readonly id: DefaultModelSlotId;
  /** Canonical server-parity slot path (e.g. `routingConfig.lightModel`). */
  readonly serverKey: string;
  readonly isOptional: boolean;
  readSlot: (config: DefaultModelConfig) => ModelSlot | null | undefined;
  writeSlot: (config: DefaultModelConfig, next: ModelSlot | null | undefined) => DefaultModelConfig;
}

function writeRoutingSubSlot(
  config: DefaultModelConfig,
  key: 'lightModel' | 'reasoningModel',
  next: ModelSlot | null | undefined,
): DefaultModelConfig {
  const routing = config.routingConfig;
  if (!routing || !next) {
    return config;
  }
  const nextRouting: RoutingConfig = { ...routing, [key]: next };
  return { ...config, routingConfig: nextRouting };
}

export const DEFAULT_MODEL_SLOT_SPECS: readonly DefaultModelSlotSpec[] = [
  {
    id: 'baseModel',
    serverKey: 'baseModel',
    isOptional: false,
    readSlot: (c) => c.baseModel,
    writeSlot: (c, next) => (next ? { ...c, baseModel: next } : c),
  },
  {
    id: 'liteModel',
    serverKey: 'liteModel',
    isOptional: false,
    readSlot: (c) => c.liteModel,
    writeSlot: (c, next) => (next ? { ...c, liteModel: next } : c),
  },
  {
    id: 'fastModeModel',
    serverKey: 'fastModeModel',
    isOptional: true,
    readSlot: (c) => c.fastModeModel,
    writeSlot: (c, next) => ({ ...c, fastModeModel: next ?? null }),
  },
  {
    id: 'visionFallbackModel',
    serverKey: 'visionFallbackModel',
    isOptional: true,
    readSlot: (c) => c.visionFallbackModel,
    writeSlot: (c, next) => ({ ...c, visionFallbackModel: next ?? null }),
  },
  {
    id: 'videoFallbackModel',
    serverKey: 'videoFallbackModel',
    isOptional: true,
    readSlot: (c) => c.videoFallbackModel,
    writeSlot: (c, next) => ({ ...c, videoFallbackModel: next ?? null }),
  },
  {
    id: 'codeModel',
    serverKey: 'codeModel',
    isOptional: true,
    readSlot: (c) => c.codeModel,
    writeSlot: (c, next) => ({ ...c, codeModel: next ?? null }),
  },
  {
    id: 'longDocModel',
    serverKey: 'longDocModel',
    isOptional: true,
    readSlot: (c) => c.longDocModel,
    writeSlot: (c, next) => ({ ...c, longDocModel: next ?? null }),
  },
  {
    id: 'backgroundEvolutionModel',
    serverKey: 'backgroundEvolutionModel',
    isOptional: true,
    readSlot: (c) => c.backgroundEvolutionModel,
    writeSlot: (c, next) => ({ ...c, backgroundEvolutionModel: next ?? null }),
  },
  {
    id: 'routingLightModel',
    serverKey: 'routingConfig.lightModel',
    isOptional: false,
    readSlot: (c) => c.routingConfig?.lightModel,
    writeSlot: (c, next) => writeRoutingSubSlot(c, 'lightModel', next),
  },
  {
    id: 'routingReasoningModel',
    serverKey: 'routingConfig.reasoningModel',
    isOptional: false,
    readSlot: (c) => c.routingConfig?.reasoningModel,
    writeSlot: (c, next) => writeRoutingSubSlot(c, 'reasoningModel', next),
  },
] as const;

export const DEFAULT_MODEL_SLOT_MAP: Record<DefaultModelSlotId, DefaultModelSlotSpec> = Object.fromEntries(
  DEFAULT_MODEL_SLOT_SPECS.map((spec) => [spec.id, spec]),
) as Record<DefaultModelSlotId, DefaultModelSlotSpec>;

export type SelectionMatcher = (selection: SingleModelSelection | null | undefined) => boolean;

/** Clear matching selections across `primary`, `fallback`, and `fallbacks[]` without silently rebinding. */
export function clearMatchingFromSlot(slot: ModelSlot, matches: SelectionMatcher): ModelSlot {
  const clearPrimary = matches(slot.primary);
  const clearFallback = matches(slot.fallback);
  const existingFallbacks = slot.fallbacks;
  const nextFallbacks =
    Array.isArray(existingFallbacks) && existingFallbacks.length > 0
      ? existingFallbacks.filter((entry) => !matches(entry))
      : existingFallbacks;
  const fallbacksChanged = Array.isArray(existingFallbacks) && Array.isArray(nextFallbacks)
    ? nextFallbacks.length !== existingFallbacks.length
    : false;

  if (!clearPrimary && !clearFallback && !fallbacksChanged) {
    return slot;
  }
  const updated: ModelSlot = {
    ...slot,
    primary: clearPrimary ? null : slot.primary,
    fallback: clearFallback ? null : slot.fallback,
  };
  if (Array.isArray(existingFallbacks)) {
    updated.fallbacks = nextFallbacks;
  }
  return updated;
}

/** Walk every slot in `DEFAULT_MODEL_SLOT_SPECS` and clear all matching selections with zero silent rebinding. */
export function clearMatchingFromDefaultConfig(
  config: DefaultModelConfig,
  matches: SelectionMatcher,
): DefaultModelConfig {
  let next = config;
  for (const spec of DEFAULT_MODEL_SLOT_SPECS) {
    const currentSlot = spec.readSlot(next);
    if (!currentSlot) {
      continue;
    }
    const cleaned = clearMatchingFromSlot(currentSlot, matches);
    if (cleaned !== currentSlot) {
      next = spec.writeSlot(next, cleaned);
    }
  }
  return next;
}

export interface DefaultConfigBinding {
  slotId: DefaultModelSlotId;
  serverKey: string;
  role: 'primary' | 'fallback' | 'fallbacks';
  fallbackIndex?: number;
  selection: SingleModelSelection;
}

/** Enumerate all active model bindings across every slot of `DefaultModelConfig` (optionally filtered by providerId). */
export function listDefaultConfigBindings(
  config: DefaultModelConfig,
  providerId?: string,
): DefaultConfigBinding[] {
  const matches = (sel: SingleModelSelection | null | undefined): sel is SingleModelSelection =>
    Boolean(sel?.providerId && sel.model && (!providerId || sel.providerId === providerId));

  const results: DefaultConfigBinding[] = [];
  for (const spec of DEFAULT_MODEL_SLOT_SPECS) {
    const slot = spec.readSlot(config);
    if (!slot) {
      continue;
    }
    if (matches(slot.primary)) {
      results.push({ slotId: spec.id, serverKey: spec.serverKey, role: 'primary', selection: slot.primary });
    }
    if (matches(slot.fallback)) {
      results.push({ slotId: spec.id, serverKey: spec.serverKey, role: 'fallback', selection: slot.fallback });
    }
    if (Array.isArray(slot.fallbacks)) {
      slot.fallbacks.forEach((entry, index) => {
        if (matches(entry)) {
          results.push({
            slotId: spec.id,
            serverKey: spec.serverKey,
            role: 'fallbacks',
            fallbackIndex: index,
            selection: entry,
          });
        }
      });
    }
  }
  return results;
}
