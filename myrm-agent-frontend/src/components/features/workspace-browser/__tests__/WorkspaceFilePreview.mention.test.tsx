/** @vitest-environment jsdom */
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { FileEntry } from '@/services/chat';
import { readWorkspaceText, type WorkspaceTextSnapshot } from '@/services/workspaceText';
import useChatStore from '@/store/useChatStore';
import { useWorkspaceDraftStore } from '@/store/useWorkspaceDraftStore';
import { WorkspaceFilePreview } from '../WorkspaceFilePreview';

const stableT = (key: string) => key;

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}));

vi.mock('@/components/features/files/FileTypeIcon', () => ({
  FileTypeIcon: () => <span data-testid="file-icon" />,
}));

vi.mock('@/services/chat', () => ({
  getWorkspaceFileContentUrl: vi.fn(() => '/content'),
}));

vi.mock('@/services/workspaceText', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/workspaceText')>()),
  readWorkspaceText: vi.fn(),
  saveWorkspaceText: vi.fn(),
  saveWorkspaceTextCopy: vi.fn(),
}));

vi.mock('@/lib/api', () => ({
  getStorageUrl: (url: string) => url,
}));

// The rich-media renderers are loaded on demand and are not what these tests are about.
vi.mock('next/dynamic', () => ({
  default: () => () => null,
}));

vi.mock('@/components/features/artifacts/renderers/MediaPreview', () => ({
  SvgPreview: () => null,
}));

const WORKSPACE = '/workspace';
const NOTES = `${WORKSPACE}/docs/notes.txt`;

const notes: FileEntry = {
  name: 'notes.txt',
  path: NOTES,
  type: 'file',
  size: 5,
  mtime: null,
  is_text: true,
  children: null,
};

const snapshot = (content: string): WorkspaceTextSnapshot => ({
  path: NOTES,
  name: 'notes.txt',
  content,
  version: 'v1',
  size: content.length,
  editable: true,
  readonlyReason: null,
  truncated: false,
});

const references = () => useChatStore.getState().mentionReferences;

beforeEach(() => {
  vi.clearAllMocks();
  useChatStore.setState({ mentionReferences: [] });
  useWorkspaceDraftStore.setState({ drafts: {} });
  vi.mocked(readWorkspaceText).mockResolvedValue(snapshot('hello'));
});

describe('WorkspaceFilePreview reference entry', () => {
  it('adds the open file to the composer by its path inside the workspace', async () => {
    render(<WorkspaceFilePreview file={notes} workspace={WORKSPACE} onClose={vi.fn()} />);
    await screen.findByText('hello');

    fireEvent.click(screen.getByTitle('mentionFile'));

    expect(references()).toEqual([
      { type: 'workspace_file', label: '@notes.txt', path: 'docs/notes.txt', source: 'workspace', size: 5 },
    ]);
    expect(toast.info).not.toHaveBeenCalled();
  });

  it('can be reached with Tab and pressed with Enter, which is how a keyboard cites the file', async () => {
    const user = userEvent.setup();
    render(<WorkspaceFilePreview file={notes} workspace={WORKSPACE} onClose={vi.fn()} />);
    await screen.findByText('hello');
    const button = screen.getByTitle('mentionFile');

    // The header's buttons come one after another in the tab order: a button left out of it would never get focus.
    for (let presses = 0; presses < 10 && document.activeElement !== button; presses += 1) {
      await user.tab();
    }
    expect(button).toHaveFocus();
    await user.keyboard('{Enter}');

    expect(references()).toHaveLength(1);
  });

  it('says the reference leaves out edits that are not saved yet', async () => {
    render(<WorkspaceFilePreview file={notes} workspace={WORKSPACE} onClose={vi.fn()} />);
    await screen.findByText('hello');
    fireEvent.click(screen.getByTitle('editMode'));
    fireEvent.change(screen.getByRole('textbox', { hidden: true }), { target: { value: 'hello!' } });

    fireEvent.click(screen.getByTitle('mentionFile'));

    expect(references()).toHaveLength(1);
    expect(toast.info).toHaveBeenCalledWith('mentionUnsavedNote');
  });
});
