/** @vitest-environment jsdom */
import { fireEvent, render, screen } from '@testing-library/react';
import { toast } from 'sonner';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { FileEntry } from '@/services/chat';
import useChatStore from '@/store/useChatStore';
import { WorkspaceFileBrowser } from '../WorkspaceFileBrowser';

const withValues = (key: string, values?: Record<string, string>) => (values ? `${key}:${values.path}` : key);

vi.mock('next-intl', () => ({
  useTranslations: () => withValues,
}));

vi.mock('sonner', () => ({
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() },
}));

vi.mock('@/components/features/files/FileTypeIcon', () => ({
  FileTypeIcon: () => <span data-testid="file-icon" />,
}));

vi.mock('@/services/chat', () => ({
  uploadToWorkspace: vi.fn(),
  mkdirInWorkspace: vi.fn(),
  renameInWorkspace: vi.fn(),
  deleteInWorkspace: vi.fn(),
}));

const entry = (path: string, over: Partial<FileEntry> = {}): FileEntry => ({
  name: path.split(/[\\/]/).pop() ?? path,
  path,
  type: 'file',
  size: 1,
  mtime: null,
  is_text: true,
  children: null,
  ...over,
});

const folder = (path: string): FileEntry => entry(path, { type: 'directory', size: null, children: [] });

function openMenuOn(name: string, workspacePath: string, node: FileEntry): void {
  render(
    <WorkspaceFileBrowser
      workspacePath={workspacePath}
      files={[node]}
      onLoadChildren={async (): Promise<void> => {}}
    />,
  );
  fireEvent.contextMenu(screen.getByText(name));
}

const store = () => useChatStore.getState();

beforeEach(() => {
  vi.clearAllMocks();
  useChatStore.setState({ inputMessage: '', mentionReferences: [] });
});

describe.each([
  ['a POSIX workspace', '/vault/project', '/vault/project/src/app', 'src/app'],
  ['a Windows workspace', 'C:\\Users\\me\\ws', 'c:\\users\\me\\ws\\src\\app', 'src/app'],
])('WorkspaceFileBrowser menu on a folder of %s', (_label, root, path, relative) => {
  it('asks the agent to organize the folder by its path inside the workspace', () => {
    openMenuOn('app', root, folder(path));

    fireEvent.click(screen.getByText('organizeFolder'));

    expect(store().inputMessage).toBe(`organizePrompt:${relative}`);
  });

  it('scopes the next message to the folder by its path inside the workspace', () => {
    openMenuOn('app', root, folder(path));

    fireEvent.click(screen.getByText('setProjectRoot'));

    expect(store().inputMessage).toBe(`scopedPrompt:${relative}`);
    expect(toast.success).toHaveBeenCalledWith(`projectRootSet:${relative}`);
  });

  it('references the folder by its path inside the workspace', () => {
    openMenuOn('app', root, folder(path));

    fireEvent.click(screen.getByText('mentionFolder'));

    expect(store().mentionReferences.map(({ type, path: referenced }) => [type, referenced])).toEqual([
      ['workspace_folder', relative],
    ]);
  });
});

describe('WorkspaceFileBrowser menu on an entry outside the workspace root', () => {
  it.each(['organizeFolder', 'setProjectRoot', 'mentionFolder'])(
    'refuses %s with a notice and changes nothing',
    (item) => {
      openMenuOn('elsewhere', '/vault/project', folder('/vault/project-2/elsewhere'));

      fireEvent.click(screen.getByText(item));

      expect(toast.error).toHaveBeenCalledWith('pathOutsideWorkspace');
      expect(store().inputMessage).toBe('');
      expect(store().mentionReferences).toEqual([]);
    },
  );
});

describe('WorkspaceFileBrowser menu on a file', () => {
  it('references the file by its path inside the workspace', () => {
    openMenuOn('a.ts', '/vault/project', entry('/vault/project/lib/a.ts'));

    fireEvent.click(screen.getByText('mentionFile'));

    expect(store().mentionReferences.map(({ type, path }) => [type, path])).toEqual([['workspace_file', 'lib/a.ts']]);
  });
});
