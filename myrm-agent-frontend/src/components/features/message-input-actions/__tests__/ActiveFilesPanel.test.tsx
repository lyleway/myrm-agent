/** @vitest-environment jsdom */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import type { Message, ProgressItem } from '@/store/chat/types';
import ActiveFilesPanel from '../ActiveFilesPanel';

// 命名空间回显：断言既覆盖键名，也覆盖所用命名空间。按命名空间缓存以保持引用稳定。
const translators = new Map<string, (key: string) => string>();
const translatorFor = (namespace: string) => {
  let t = translators.get(namespace);
  if (!t) {
    t = (key: string) => `${namespace}.${key}`;
    translators.set(namespace, t);
  }
  return t;
};

vi.mock('next-intl', () => ({
  useTranslations: (namespace: string) => translatorFor(namespace),
}));

const chatState = vi.hoisted(() => ({
  messages: [] as Message[],
  loading: false,
  workspaceDir: null as string | null,
  chatId: null as string | null,
}));
vi.mock('@/store/useChatStore', () => ({
  default: (selector: (state: typeof chatState) => unknown) => selector(chatState),
}));

const portalState = vi.hoisted(() => ({ openArtifact: vi.fn(), setCachedContent: vi.fn() }));
vi.mock('@/store/useArtifactPortalStore', () => ({
  default: (selector: (state: typeof portalState) => unknown) => selector(portalState),
}));

const openWorkspaceFileInPortal = vi.hoisted(() => vi.fn().mockResolvedValue(undefined));
vi.mock('@/services/deliverable/openWorkspaceFileInPortal', () => ({ openWorkspaceFileInPortal }));

type FileItem = {
  file_path: string;
  line_range?: string;
  action_type?: string;
  size_bytes?: string;
  diff?: string;
  diff_truncated?: boolean;
};

const DIFF = ['--- a/a.py', '+++ b/a.py', '@@ -1 +1 @@', '-old', '+new'].join('\n');

const assistantTouching = (items: FileItem[]): Message =>
  ({
    role: 'assistant',
    progressSteps: [{ step_key: 'file_editor', tool_name: 'view_file', items } satisfies ProgressItem],
  }) as Message;

const chips = () => screen.getAllByTestId('active-file-chip');

describe('ActiveFilesPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    chatState.messages = [];
    chatState.loading = false;
    chatState.workspaceDir = null;
    chatState.chatId = null;
  });

  it('renders nothing while the last message is not from the assistant', () => {
    chatState.messages = [{ role: 'user' } as Message];

    const { container } = render(<ActiveFilesPanel />);

    expect(container).toBeEmptyDOMElement();
  });

  it('renders nothing when no step touched a file', () => {
    chatState.messages = [
      { role: 'assistant', progressSteps: [{ step_key: 'thinking', items: 'plain text' }] } as Message,
    ];

    const { container } = render(<ActiveFilesPanel />);

    expect(container).toBeEmptyDOMElement();
  });

  it('shows one chip per file carrying the attributes the end-to-end tests read', () => {
    chatState.messages = [
      assistantTouching([
        { file_path: 'a.py', action_type: 'write', diff: DIFF, diff_truncated: true },
        { file_path: 'b.py' },
      ]),
    ];

    render(<ActiveFilesPanel />);

    expect(screen.getByText('chat.activeFiles.title')).toBeInTheDocument();
    expect(
      chips().map((chip) => ({
        filename: chip.dataset.filename,
        diff: chip.dataset.diff,
        diffTruncated: chip.dataset.diffTruncated,
      })),
    ).toEqual([
      { filename: 'a.py', diff: '1', diffTruncated: '1' },
      { filename: 'b.py', diff: '0', diffTruncated: '0' },
    ]);
  });

  it('folds files beyond the fifth into a counted summary', () => {
    chatState.messages = [
      assistantTouching(Array.from({ length: 7 }, (_, index) => ({ file_path: `file${index}.py` }))),
    ];

    render(<ActiveFilesPanel />);

    expect(chips()).toHaveLength(5);
    expect(screen.getByText('+2 chat.activeFiles.more')).toBeInTheDocument();
  });

  it('opens the diff from memory when the chip carries one, without reading the workspace', () => {
    chatState.messages = [
      assistantTouching([{ file_path: 'a.py', action_type: 'write', diff: DIFF, diff_truncated: true }]),
    ];

    render(<ActiveFilesPanel />);
    fireEvent.click(chips()[0]);

    expect(portalState.setCachedContent).toHaveBeenCalledWith('mem-diff-a.py', DIFF);
    expect(portalState.openArtifact).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'mem-diff-a.py', filename: 'a.py (Diff)', language: 'diff', size: DIFF.length }),
      { diffPreviewTruncated: true },
    );
    expect(openWorkspaceFileInPortal).not.toHaveBeenCalled();
  });

  it('previews a chip without a diff through the workspace portal', async () => {
    chatState.workspaceDir = '/ws';
    chatState.chatId = 'chat-1';
    chatState.messages = [assistantTouching([{ file_path: 'b.py', line_range: '3-9', size_bytes: '2048' }])];

    render(<ActiveFilesPanel />);
    fireEvent.click(chips()[0]);

    await waitFor(() => expect(openWorkspaceFileInPortal).toHaveBeenCalledTimes(1));
    expect(openWorkspaceFileInPortal).toHaveBeenCalledWith(
      expect.objectContaining({
        artifact: expect.objectContaining({ id: 'mem-b.py', filename: 'b.py', size: 2048, language: 'py' }),
        browsePath: 'b.py',
        chatId: 'chat-1',
        workspaceDir: '/ws',
        portalOpenOptions: { lineRange: '3-9' },
      }),
    );
    expect(portalState.openArtifact).not.toHaveBeenCalled();
  });

  it('does nothing for a chip without a diff when neither workspace nor chat is known', () => {
    chatState.messages = [assistantTouching([{ file_path: 'b.py' }])];

    render(<ActiveFilesPanel />);
    fireEvent.click(chips()[0]);

    expect(openWorkspaceFileInPortal).not.toHaveBeenCalled();
    expect(portalState.openArtifact).not.toHaveBeenCalled();
  });
});
