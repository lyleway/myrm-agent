/** @vitest-environment jsdom */
import { renderHook } from '@testing-library/react';
import { toast } from 'sonner';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { FileEntry } from '@/services/chat';
import type { WorkspaceTextSnapshot } from '@/services/workspaceText';
import useChatStore from '@/store/useChatStore';
import { useWorkspaceDraftStore } from '@/store/useWorkspaceDraftStore';
import { useWorkspaceMention } from '../useWorkspaceMention';

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({ useTranslations: () => stableT }));

vi.mock('sonner', () => ({ toast: { error: vi.fn(), info: vi.fn() } }));

const WORKSPACE = '/vault/chat-1';

const entry = (path: string, over: Partial<FileEntry> = {}): FileEntry => ({
  name: path.split(/[\\/]/).pop() ?? path,
  path,
  type: 'file',
  size: 10,
  mtime: null,
  is_text: true,
  children: null,
  ...over,
});

const folder = (path: string): FileEntry => entry(path, { type: 'directory', size: null, children: [] });

const savedBase = (path: string): WorkspaceTextSnapshot => ({
  path,
  name: 'Hello.ts',
  content: 'saved',
  version: 'v1',
  size: 5,
  editable: true,
  readonlyReason: null,
  truncated: false,
});

const references = () => useChatStore.getState().mentionReferences;

beforeEach(() => {
  vi.clearAllMocks();
  useChatStore.setState({ mentionReferences: [] });
  useWorkspaceDraftStore.setState({ drafts: {} });
});

describe('useWorkspaceMention', () => {
  it('references a file by its path inside the workspace', () => {
    const { result } = renderHook(() => useWorkspaceMention(WORKSPACE));

    result.current(entry(`${WORKSPACE}/src/Hello.ts`));

    expect(references()).toEqual([
      { type: 'workspace_file', label: '@Hello.ts', path: 'src/Hello.ts', source: 'workspace', size: 10 },
    ]);
    expect(toast.error).not.toHaveBeenCalled();
    expect(toast.info).not.toHaveBeenCalled();
  });

  it('references a folder as a folder', () => {
    const { result } = renderHook(() => useWorkspaceMention(WORKSPACE));

    result.current(folder(`${WORKSPACE}/src`));

    expect(references()).toEqual([
      { type: 'workspace_folder', label: '@src', path: 'src', source: 'workspace', size: null },
    ]);
    expect(toast.info).not.toHaveBeenCalled();
  });

  it('cuts a Windows-form workspace by its own writing', () => {
    const { result } = renderHook(() => useWorkspaceMention('C:\\Users\\me\\ws'));

    result.current(entry('c:\\users\\ME\\ws\\docs\\Notes.md'));

    expect(references().map(({ path }) => path)).toEqual(['docs/Notes.md']);
  });

  it('refuses an entry the workspace root cannot be cut from and adds nothing', () => {
    const { result } = renderHook(() => useWorkspaceMention(WORKSPACE));

    result.current(entry('/vault/chat-12/Hello.ts'));
    result.current(entry('C:\\vault\\chat-1\\Hello.ts'));

    expect(references()).toEqual([]);
    expect(toast.error).toHaveBeenCalledTimes(2);
    expect(toast.error).toHaveBeenCalledWith('pathOutsideWorkspace');
  });

  it('says so when the file holds unsaved edits, because the reference points at the saved file', () => {
    const path = `${WORKSPACE}/Hello.ts`;
    useWorkspaceDraftStore.getState().keep(WORKSPACE, path, savedBase(path), 'edited');
    const { result } = renderHook(() => useWorkspaceMention(WORKSPACE));

    result.current(entry(path));

    expect(references()).toHaveLength(1);
    expect(toast.info).toHaveBeenCalledWith('mentionUnsavedNote');
  });

  it('keeps quiet about unsaved edits of another file', () => {
    const path = `${WORKSPACE}/Hello.ts`;
    useWorkspaceDraftStore.getState().keep(WORKSPACE, `${WORKSPACE}/Other.ts`, savedBase(path), 'edited');
    const { result } = renderHook(() => useWorkspaceMention(WORKSPACE));

    result.current(entry(path));

    expect(references()).toHaveLength(1);
    expect(toast.info).not.toHaveBeenCalled();
  });

  it('adds the same entry once', () => {
    const { result } = renderHook(() => useWorkspaceMention(WORKSPACE));

    result.current(entry(`${WORKSPACE}/Hello.ts`));
    result.current(entry(`${WORKSPACE}/Hello.ts`));

    expect(references()).toHaveLength(1);
  });

  it('stays the same function while the workspace does', () => {
    const { result, rerender } = renderHook(({ workspace }) => useWorkspaceMention(workspace), {
      initialProps: { workspace: WORKSPACE },
    });
    const first = result.current;

    rerender({ workspace: WORKSPACE });
    expect(result.current).toBe(first);

    rerender({ workspace: '/vault/chat-2' });
    expect(result.current).not.toBe(first);
  });
});
