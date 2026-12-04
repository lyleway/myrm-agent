/**
 * [INPUT]
 * - @/store/chat/types::{DEFAULT_ENABLED_BUILTIN_TOOLS, isBuiltinToolId, BuiltinToolId} (POS: Built-in tool IDs, the selection a chat starts with, and the check that tells a live ID from a retired one)
 *
 * [OUTPUT]
 * - readStoredBuiltinTools: the built-in tool selection kept in localStorage, or the default selection when none is usable.
 *
 * [POS]
 * Reads the persisted built-in tool selection for the chat store, which starts from it and reads it again once the page
 * has hydrated. A stored list outlives tool retirements, so an ID the product no longer ships is dropped here: the
 * server rejects a retired ID in any Agent-mode request.
 */
import { DEFAULT_ENABLED_BUILTIN_TOOLS, isBuiltinToolId, type BuiltinToolId } from '@/store/chat/types';

export function readStoredBuiltinTools(): BuiltinToolId[] {
  if (typeof window === 'undefined') {
    return [...DEFAULT_ENABLED_BUILTIN_TOOLS];
  }

  const stored = localStorage.getItem('currentBuiltinTools');
  if (!stored) {
    return [...DEFAULT_ENABLED_BUILTIN_TOOLS];
  }

  try {
    const parsed = JSON.parse(stored) as string[];
    const legacyMinimal: BuiltinToolId[] = ['web_search', 'memory'];
    const isLegacyMinimal =
      parsed.length === legacyMinimal.length && legacyMinimal.every((toolId) => parsed.includes(toolId));
    if (isLegacyMinimal) {
      return [...DEFAULT_ENABLED_BUILTIN_TOOLS];
    }
    return parsed.filter(isBuiltinToolId);
  } catch {
    return [...DEFAULT_ENABLED_BUILTIN_TOOLS];
  }
}
