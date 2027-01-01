/**
 * [INPUT]
 * - hast element tree produced by rehypeRaw (POS: raw HTML in chat markdown)
 *
 * [OUTPUT]
 * - rehypeUnwrapRawVector: unwraps model-authored svg/path/line elements to their text children
 *
 * [POS]
 * Chat messages allow svg/path/line so KaTeX can draw roots, vectors, braces and arrows. This plugin always runs
 * after rehypeRaw (even when the math pipeline is not loaded yet) so the only SVG that reaches the whitelist is
 * KaTeX's own output.
 */
import type { Element, Root as HastRoot } from 'hast';
import type { Plugin } from 'unified';
import { visit } from 'unist-util-visit';

const VECTOR_TAGS = new Set(['svg', 'path', 'line']);

export const rehypeUnwrapRawVector: Plugin<[], HastRoot> = () => (tree) => {
  visit(tree, 'element', (node: Element, index, parent) => {
    if (!VECTOR_TAGS.has(node.tagName) || !parent || index === undefined) {
      return;
    }
    parent.children.splice(index, 1, ...node.children);
    // The spliced-in children now sit at this index, and visiting resumes there, so nested vector tags go too.
    return index;
  });
};
