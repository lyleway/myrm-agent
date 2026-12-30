/** @vitest-environment jsdom */
import React from 'react';
import { render, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { StandaloneCodeEditor, IStandaloneDiffEditor, Monaco } from '@/lib/code-editor-types';

vi.mock('@/lib/theme', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }));

import { CodeEditorImpl } from '../code-editor-impl';
import { DiffEditorImpl } from '../diff-editor-impl';

beforeEach(() => {
  // jsdom lacks layout metrics that CodeMirror probes while measuring text ranges.
  if (!Range.prototype.getClientRects) {
    Range.prototype.getClientRects = () => [] as unknown as DOMRectList;
  }
});

describe('CodeEditorImpl (CodeMirror compatibility layer)', () => {
  it('mounts, reports value changes, exposes facade model/selection/edits', async () => {
    const mounted: { editor: StandaloneCodeEditor | null; monaco: Monaco | null } = { editor: null, monaco: null };
    const onChange = vi.fn();
    const { container } = render(
      <CodeEditorImpl
        defaultValue={'const a = 1;\nconst b = 2;'}
        language="javascript"
        options={{ lineNumbers: 'off', wordWrap: 'on', fontSize: 13 }}
        onChange={onChange}
        onMount={(editor, monaco) => {
          mounted.editor = editor;
          mounted.monaco = monaco;
        }}
      />,
    );
    await waitFor(() => expect(mounted.editor).not.toBeNull());
    expect(container.querySelector('.cm-editor')).not.toBeNull();
    expect(mounted.monaco?.Range).toBeTypeOf('function');

    const editor = mounted.editor as StandaloneCodeEditor;
    const model = editor.getModel();
    expect(model?.getValue()).toBe('const a = 1;\nconst b = 2;');
    expect(model?.getLinesContent()).toEqual(['const a = 1;', 'const b = 2;']);

    editor.executeEdits('test', [
      {
        range: { startLineNumber: 1, startColumn: 7, endLineNumber: 1, endColumn: 8 },
        text: 'x',
      },
    ]);
    expect(editor.getModel()?.getValue()).toBe('const x = 1;\nconst b = 2;');
    expect(onChange).toHaveBeenCalled();

    editor.setSelection({ startLineNumber: 1, startColumn: 7, endLineNumber: 1, endColumn: 8 });
    expect(editor.getSelection()?.startLineNumber).toBe(1);
    expect(editor.getSelection()?.isEmpty()).toBe(false);
    expect(editor.getModel()?.getValueInRange(editor.getSelection()!)).toBe('x');

    const ids = editor.deltaDecorations([], [
      {
        range: new mounted.monaco!.Range(1, 1, 1, 1),
        options: { isWholeLine: true, className: 'bg-primary/20' },
      },
    ]);
    expect(ids).toHaveLength(1);
    editor.revealLineInCenter(2);
    expect(editor.getDomNode()).toBeInstanceOf(HTMLElement);
    editor.focus();
    editor.dispose();
  });

  it('syncs a controlled value prop and diffs side-by-side/unified', async () => {
    const diff: { editor: IStandaloneDiffEditor | null } = { editor: null };
    const onChange = vi.fn();
    const { rerender, container } = render(
      <DiffEditorImpl
        original="a"
        modified="b"
        language="plaintext"
        options={{ readOnly: false, renderSideBySide: true }}
        onChange={onChange}
        onMount={(editor) => {
          diff.editor = editor;
        }}
      />,
    );
    await waitFor(() => expect(diff.editor).not.toBeNull());
    expect(container.querySelector('.cm-mergeView')).not.toBeNull();
    expect(diff.editor?.getModifiedEditor().getValue()).toBe('b');
    diff.editor?.getModifiedEditor().executeEdits('test', [
      { range: { startLineNumber: 1, startColumn: 2, endLineNumber: 1, endColumn: 2 }, text: 'c' },
    ]);
    expect(diff.editor?.getModifiedEditor().getValue()).toBe('bc');
    expect(onChange).toHaveBeenCalled();

    rerender(
      <DiffEditorImpl
        original="a"
        modified="bc"
        language="plaintext"
        options={{ readOnly: true, renderSideBySide: false }}
      />,
    );
    await waitFor(() => expect(diff.editor?.getModifiedEditor().getValue()).toBe('bc'));
  });
});
