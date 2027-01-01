import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChangeKind, DiffScope, FileDiff, WorktreeDiff } from '@/services/sessionWorktreeTypes';
import { deferred } from '@/test-utils/deferred';

import { WorktreeDiffList } from '../WorktreeDiffList';

const hoisted = vi.hoisted(() => ({ diff: vi.fn() }));

vi.mock('use-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('@/lib/diff/DiffViewer', () => ({
  DiffViewer: ({ diff }: { diff: string }) => <pre data-testid="diff">{diff}</pre>,
}));
vi.mock('@/services/sessionWorktrees', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/sessionWorktrees')>()),
  getWorktreeDiff: (...args: unknown[]) => hoisted.diff(...args),
}));

const file = (path: string, kind: ChangeKind = 'modified', overrides: Partial<FileDiff> = {}): FileDiff => ({
  path,
  kind,
  original: 'old\n',
  current: 'new\n',
  binary: false,
  truncated: false,
  additions: 1,
  deletions: 1,
  ...overrides,
});

const listOf = (...files: FileDiff[]): WorktreeDiff => ({ files, more: false });

function renderList(refreshKey = 'a') {
  const element = (key: string) => <WorktreeDiffList chatId="chat-1" worktreeId="wt-1" refreshKey={key} />;
  const view = render(element(refreshKey));
  return { refresh: (key: string) => view.rerender(element(key)) };
}

const scopeButton = (name: string) => screen.getByRole('button', { name });
const rowToggle = (path: string) => screen.getByTitle(path).closest('button') as HTMLElement;

beforeEach(() => {
  vi.resetAllMocks();
  hoisted.diff.mockResolvedValue(listOf(file('src/a.ts')));
});

describe('WorktreeDiffList reading', () => {
  it('asks for everything done so far first, showing that it is reading until the files arrive', async () => {
    const pending = deferred<WorktreeDiff>();
    hoisted.diff.mockReturnValue(pending.promise);
    renderList();

    expect(screen.getByText('Reading changes')).toBeInTheDocument();
    expect(scopeButton('Everything so far')).toHaveAttribute('aria-pressed', 'true');
    expect(scopeButton('Not committed yet')).toHaveAttribute('aria-pressed', 'false');
    expect(hoisted.diff).toHaveBeenCalledExactlyOnceWith('chat-1', 'wt-1', 'since-start');

    await act(async () => pending.resolve(listOf(file('src/a.ts'))));

    expect(screen.queryByText('Reading changes')).toBeNull();
    expect(screen.getByTitle('src/a.ts')).toBeInTheDocument();
  });

  it.each([
    { kind: 'added' as const, letter: 'A' },
    { kind: 'untracked' as const, letter: 'A' },
    { kind: 'deleted' as const, letter: 'D' },
    { kind: 'renamed' as const, letter: 'R' },
    { kind: 'modified' as const, letter: 'M' },
    { kind: 'conflicted' as const, letter: 'M' },
  ])('marks a $kind file with $letter', async ({ kind, letter }) => {
    hoisted.diff.mockResolvedValue(listOf(file('src/a.ts', kind)));
    renderList();

    expect(await screen.findByText(letter)).toBeInTheDocument();
  });

  it('says there are no changes yet', async () => {
    hoisted.diff.mockResolvedValue(listOf());
    renderList();

    expect(await screen.findByText('No changes yet.')).toBeInTheDocument();
  });

  it('says when more files changed than are listed', async () => {
    hoisted.diff.mockResolvedValue({ files: [file('src/a.ts')], more: true });
    renderList();

    expect(await screen.findByText('More files changed than are listed here.')).toBeInTheDocument();
  });

  it('says the changes could not be read', async () => {
    hoisted.diff.mockRejectedValue(new Error('offline'));
    renderList();

    expect(await screen.findByText('Could not read the changes.')).toBeInTheDocument();
  });
});

describe('WorktreeDiffList scope', () => {
  it('reads again for the other scope, showing that it is reading, and not for the one already shown', async () => {
    const pending = deferred<WorktreeDiff>();
    renderList();
    await screen.findByTitle('src/a.ts');
    hoisted.diff.mockReturnValue(pending.promise);

    fireEvent.click(scopeButton('Everything so far'));
    expect(hoisted.diff).toHaveBeenCalledTimes(1);
    expect(screen.getByTitle('src/a.ts')).toBeInTheDocument();
    expect(screen.queryByText('Reading changes')).toBeNull();

    fireEvent.click(scopeButton('Not committed yet'));
    expect(hoisted.diff).toHaveBeenLastCalledWith('chat-1', 'wt-1', 'uncommitted');
    expect(screen.getByText('Reading changes')).toBeInTheDocument();
    expect(screen.queryByTitle('src/a.ts')).toBeNull();
    expect(scopeButton('Not committed yet')).toHaveAttribute('aria-pressed', 'true');

    await act(async () => pending.resolve(listOf(file('src/b.ts'))));
    expect(screen.getByTitle('src/b.ts')).toBeInTheDocument();
  });

  it('never shows the answer for a scope that is no longer the one chosen', async () => {
    const first = deferred<WorktreeDiff>();
    const second = deferred<WorktreeDiff>();
    hoisted.diff.mockImplementation((_chat: string, _worktree: string, scope: DiffScope) =>
      scope === 'since-start' ? first.promise : second.promise,
    );
    renderList();
    fireEvent.click(scopeButton('Not committed yet'));

    await act(async () => second.resolve(listOf(file('src/uncommitted.ts'))));
    await act(async () => first.resolve(listOf(file('src/since-start.ts'))));

    expect(screen.getByTitle('src/uncommitted.ts')).toBeInTheDocument();
    expect(screen.queryByTitle('src/since-start.ts')).toBeNull();
  });
});

describe('WorktreeDiffList when the copy moves', () => {
  it('reads again without showing the reading state, so the list does not flash', async () => {
    const { refresh } = renderList('a');
    await screen.findByTitle('src/a.ts');
    const pending = deferred<WorktreeDiff>();
    hoisted.diff.mockReturnValue(pending.promise);

    refresh('b');

    expect(hoisted.diff).toHaveBeenCalledTimes(2);
    expect(screen.queryByText('Reading changes')).toBeNull();
    expect(screen.getByTitle('src/a.ts')).toBeInTheDocument();

    await act(async () => pending.resolve(listOf(file('src/a.ts'), file('src/c.ts', 'added'))));
    expect(screen.getByTitle('src/c.ts')).toBeInTheDocument();
  });

  it('keeps the files the person opened open', async () => {
    const { refresh } = renderList('a');
    await screen.findByTitle('src/a.ts');
    fireEvent.click(rowToggle('src/a.ts'));
    expect(await screen.findByTestId('diff')).toBeInTheDocument();

    refresh('b');
    await act(async () => undefined);

    expect(rowToggle('src/a.ts')).toHaveAttribute('aria-expanded', 'true');
    expect(await screen.findByTestId('diff')).toBeInTheDocument();
  });

  it('keeps the list on screen when the read fails, since the files are still there', async () => {
    const { refresh } = renderList('a');
    await screen.findByTitle('src/a.ts');
    hoisted.diff.mockRejectedValue(new Error('offline'));

    refresh('b');
    await act(async () => undefined);

    expect(screen.getByTitle('src/a.ts')).toBeInTheDocument();
    expect(screen.queryByText('Could not read the changes.')).toBeNull();
  });

  it('recovers from a failed first read when the copy moves', async () => {
    hoisted.diff.mockRejectedValueOnce(new Error('offline'));
    const { refresh } = renderList('a');
    await screen.findByText('Could not read the changes.');

    refresh('b');

    expect(await screen.findByTitle('src/a.ts')).toBeInTheDocument();
    expect(screen.queryByText('Could not read the changes.')).toBeNull();
  });
});

describe('WorktreeDiffList a file', () => {
  it('opens to show its diff and closes again', async () => {
    renderList();
    await screen.findByTitle('src/a.ts');
    expect(screen.queryByTestId('diff')).toBeNull();

    fireEvent.click(rowToggle('src/a.ts'));
    expect((await screen.findByTestId('diff')).textContent).toContain('+new');

    fireEvent.click(rowToggle('src/a.ts'));
    expect(screen.queryByTestId('diff')).toBeNull();
  });

  it('copies the diff it shows to the clipboard', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    renderList();
    await screen.findByTitle('src/a.ts');
    fireEvent.click(rowToggle('src/a.ts'));

    fireEvent.click(screen.getByRole('button', { name: /copy/i }));

    await vi.waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    expect(writeText.mock.calls[0][0]).toContain('+new');
  });
});
