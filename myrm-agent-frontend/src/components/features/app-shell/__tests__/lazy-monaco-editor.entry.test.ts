/**
 * 编辑器依赖边界：产品源码不再以值导入 monaco-editor / @monaco-editor/react；
 * 编辑器引擎统一经本地 CodeMirror 实现模块进入应用。
 */
import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const SRC_ROOT = path.resolve(process.cwd(), 'src');
const FORBIDDEN = /(?:from\s+['"](?:monaco-editor|@monaco-editor\/react)['"]|import\(\s*['"](?:monaco-editor|@monaco-editor\/react)['"]\s*\))/;

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      return entry.name === '__tests__' || entry.name === 'node_modules' ? [] : sourceFiles(full);
    }
    return /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [full] : [];
  });
}

describe('Font/editor dependency boundary', () => {
  it('has no value imports of Monaco packages anywhere in src', () => {
    const offenders = sourceFiles(SRC_ROOT)
      .filter((file) => FORBIDDEN.test(readFileSync(file, 'utf8')))
      .map((file) => path.relative(SRC_ROOT, file));
    expect(offenders).toEqual([]);
  });

  it('keeps the shared CodeMirror implementations discoverable', () => {
    for (const relative of [
      'components/features/app-shell/code-editor-impl.tsx',
      'components/features/app-shell/diff-editor-impl.tsx',
    ]) {
      expect(readFileSync(path.join(SRC_ROOT, relative), 'utf8')).toMatch(/@codemirror|MergeView|EditorView/);
    }
  });
});
