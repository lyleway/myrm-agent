/**
 * lazy-monaco-editor 契约：编辑器主题由包装统一决定（跟随应用明暗，调用方不能覆盖）；
 * 内部实现是本地 CodeMirror 6 chunk，保持与原 Monaco 组件相同的导出路径与 props 透传。
 */
import React from 'react';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

interface StubProps {
  theme?: string;
  language?: string;
  original?: string;
}

const { appTheme } = vi.hoisted(() => ({ appTheme: { resolved: 'light' as string | undefined } }));

vi.mock('@/lib/theme', () => ({ useTheme: () => ({ resolvedTheme: appTheme.resolved }) }));
vi.mock('../code-editor-impl', () => ({
  CodeEditorImpl: (props: StubProps) => (
    <div data-testid="editor" data-theme={props.theme} data-language={props.language} />
  ),
}));
vi.mock('../diff-editor-impl', () => ({
  DiffEditorImpl: (props: StubProps) => <div data-testid="diff" data-theme={props.theme} data-original={props.original} />,
}));

import { LazyMonacoDiffEditor, LazyMonacoEditor } from '../lazy-monaco-editor';

describe('LazyMonacoEditor theme', () => {
  it.each([
    ['dark', 'vs-dark'],
    ['light', 'vs'],
    [undefined, 'vs'],
  ])('follows the app theme (%s)', async (resolved, expected) => {
    appTheme.resolved = resolved;
    render(<LazyMonacoEditor />);
    expect((await screen.findByTestId('editor')).dataset.theme).toBe(expected);
  });

  it('cannot be given a theme by the caller', async () => {
    appTheme.resolved = 'dark';
    render(<LazyMonacoEditor {...({ theme: 'hc-black' } as object)} />);
    expect((await screen.findByTestId('editor')).dataset.theme).toBe('vs-dark');
  });

  it('passes the other props through', async () => {
    render(<LazyMonacoEditor language="json" />);
    expect((await screen.findByTestId('editor')).dataset.language).toBe('json');
  });
});

describe('LazyMonacoDiffEditor theme', () => {
  it.each([
    ['dark', 'vs-dark'],
    ['light', 'vs'],
    [undefined, 'vs'],
  ])('follows the app theme (%s)', async (resolved, expected) => {
    appTheme.resolved = resolved;
    render(<LazyMonacoDiffEditor />);
    expect((await screen.findByTestId('diff')).dataset.theme).toBe(expected);
  });

  it('cannot be given a theme by the caller', async () => {
    appTheme.resolved = 'dark';
    render(<LazyMonacoDiffEditor {...({ theme: 'hc-black' } as object)} />);
    expect((await screen.findByTestId('diff')).dataset.theme).toBe('vs-dark');
  });

  it('passes the other props through', async () => {
    render(<LazyMonacoDiffEditor original="before" />);
    expect((await screen.findByTestId('diff')).dataset.original).toBe('before');
  });
});
