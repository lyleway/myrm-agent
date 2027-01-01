/**
 * [INPUT]
 * src/app/globals.css 与 src/app/workspace-code-editor.css 全文。
 * [OUTPUT]
 * Vitest: 工作区 CodeMirror 编辑器的底色合约存在（编辑区与行号槽取应用的 --background，且规则不在 cascade layer 里），且被全局样式引入。
 * [POS]
 * 防退化守卫：编辑器底色必须跟随应用 token；这条规则一旦被挪进 @layer，层叠顺序改变可能让主题底色透出。
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const read = (file: string): string => readFileSync(resolve(process.cwd(), 'src/app', file), 'utf8');

describe('workspace code editor stylesheet', () => {
  const css = read('workspace-code-editor.css');
  const rules = css.replace(/\/\*[\s\S]*?\*\//g, '');

  it('is part of the global stylesheet', () => {
    expect(read('globals.css')).toContain("@import './workspace-code-editor.css';");
  });

  it('paints the editor and its line-number gutter with the page background', () => {
    const editorBlock = rules.match(/\.workspace-code-editor\s+\.cm-editor\s*\{([^}]*)\}/)?.[1] ?? '';
    const gutterBlock = rules.match(/\.workspace-code-editor\s+\.cm-gutters\s*\{([^}]*)\}/)?.[1] ?? '';
    expect(editorBlock).toMatch(/background:\s*var\(--background\)/);
    expect(gutterBlock).toMatch(/background:\s*var\(--background\)/);
  });

  it('stays outside any cascade layer so the surface rule is not weakened by ordering', () => {
    expect(rules).not.toContain('@layer');
  });

  it('names no colour of its own', () => {
    expect(rules).not.toMatch(/#[0-9a-f]{3,8}\b|rgb\(|hsl\(|oklch\(/i);
  });
});
