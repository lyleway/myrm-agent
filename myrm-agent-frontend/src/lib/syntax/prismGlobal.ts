/**
 * The highlighter's Prism instance, published on the global scope for the grammar scripts.
 *
 * [INPUT]
 * - prism-react-renderer::Prism (POS: the highlighter's own Prism instance, which ships 28 grammars)
 *
 * [OUTPUT]
 * - Prism: that same instance, also available as `globalThis.Prism`
 *
 * [POS]
 * The grammar scripts in prismjs/components register on a free `Prism` identifier, which resolves to the global. This
 * module is the one place that sets it. prism.ts imports it before any grammar, and ES modules evaluate their imports in
 * statement order, so the global exists when the first grammar runs.
 */
import { Prism as PrismInstance } from 'prism-react-renderer';

// A production bundle drops a bare `globalThis.X = ...` statement whose module has no other effect, so the assignment
// is made inside a call whose result is the export: the bundle has to keep the call to keep the export.
function publishToGlobal(prism: typeof PrismInstance): typeof PrismInstance {
  (globalThis as { Prism?: typeof PrismInstance }).Prism = prism;
  return prism;
}

export const Prism = publishToGlobal(PrismInstance);
