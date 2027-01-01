/**
 * 懒加载契约：包装固定加载本地 CodeMirror chunk（code-editor-impl / diff-editor-impl），
 * 不引用外部 Monaco 或 CDN；两种编辑器首次渲染即从对应 chunk 输出内容。
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';
import React from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/theme', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }));
vi.mock('../code-editor-impl', () => ({ CodeEditorImpl: () => <div data-testid="editor" /> }));
vi.mock('../diff-editor-impl', () => ({ DiffEditorImpl: () => <div data-testid="diff" /> }));

import { LazyMonacoDiffEditor, LazyMonacoEditor } from '../lazy-monaco-editor';

afterEach(() => cleanup());

describe('local code editor loader', () => {
  it('imports local CodeMirror implementations and never external Monaco', () => {
    const source = readFileSync(
      path.resolve(process.cwd(), 'src/components/features/app-shell/lazy-monaco-editor.tsx'),
      'utf8',
    );
    expect(source).toContain("import('./code-editor-impl')");
    expect(source).toContain("import('./diff-editor-impl')");
    expect(source).not.toContain('@monaco-editor/react');
    expect(source).not.toMatch(/from ['"]monaco-editor['"]/);
  });

  it('renders the lazy editor and diff editor once their chunks load', async () => {
    render(<LazyMonacoEditor />);
    render(<LazyMonacoDiffEditor />);
    expect(await screen.findByTestId('editor')).toBeInTheDocument();
    expect(await screen.findByTestId('diff')).toBeInTheDocument();
  });
});
