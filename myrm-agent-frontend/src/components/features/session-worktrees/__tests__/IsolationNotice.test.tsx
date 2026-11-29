import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Isolation, SetupResult, SkippedRoot } from '@/services/sessionWorktreeTypes';

import { IsolationNotice } from '../IsolationNotice';
import { worktree } from './fixtures';

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));

const outcome = (overrides: Partial<Isolation> = {}): Isolation => ({
  worktrees: [worktree()],
  created: ['wt-1'],
  skipped: [],
  uncommittedInSource: {},
  setup: {},
  ...overrides,
});

const skipped = (root: string, reason: SkippedRoot['reason']): SkippedRoot => ({ root, reason, message: 'English' });

const setup = (overrides: Partial<SetupResult> = {}): SetupResult => ({
  copied: [],
  linked: [],
  skipped: [],
  commandOk: null,
  outputTail: '',
  ...overrides,
});

afterEach(() => vi.restoreAllMocks());

describe('IsolationNotice', () => {
  it('says nothing when giving the chat copies was uneventful', () => {
    const { container } = render(<IsolationNotice outcome={outcome()} onDismiss={vi.fn()} />);

    expect(container).toBeEmptyDOMElement();
  });

  it.each([
    {
      reason: 'not-a-repository' as const,
      text: 'docs is not a git repository, so the agent keeps working in the folder itself.',
    },
    {
      reason: 'no-commits' as const,
      text: 'docs has no commits yet, so the agent keeps working in the folder itself.',
    },
    {
      reason: 'create-failed' as const,
      text: 'A copy of docs could not be created, so the agent keeps working in the folder itself.',
    },
  ])('says why a folder got no copy when it $reason', ({ reason, text }) => {
    render(<IsolationNotice outcome={outcome({ skipped: [skipped('/work/docs', reason)] })} onDismiss={vi.fn()} />);

    expect(screen.getByRole('region', { name: 'About the new copies' })).toHaveTextContent(text);
  });

  it('says how many uncommitted files of their own folder the copy does not have, leaving out folders without any', () => {
    render(
      <IsolationNotice
        outcome={outcome({ uncommittedInSource: { '/work/api': 3, '/work/web': 1, '/work/docs': 0 } })}
        onDismiss={vi.fn()}
      />,
    );

    expect(
      screen.getByText('api has 3 uncommitted files that are not in the copy, which starts from the last commit.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('web has 1 uncommitted file that is not in the copy, which starts from the last commit.'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/docs/)).toBeNull();
  });

  it('says a setup command failed, with the end of its output, so the reason is at hand', () => {
    render(
      <IsolationNotice
        outcome={outcome({ setup: { 'wt-1': setup({ commandOk: false, outputTail: 'bun: command not found' }) } })}
        onDismiss={vi.fn()}
      />,
    );

    expect(screen.getByText('The setup command for api did not finish successfully.')).toBeInTheDocument();
    expect(screen.getByText('bun: command not found')).toBeInTheDocument();
  });

  it('shows no output box for a failed command that printed nothing', () => {
    const { container } = render(
      <IsolationNotice outcome={outcome({ setup: { 'wt-1': setup({ commandOk: false }) } })} onDismiss={vi.fn()} />,
    );

    expect(screen.getByText(/did not finish successfully/)).toBeInTheDocument();
    expect(container.querySelector('pre')).toBeNull();
  });

  it.each([
    { name: 'succeeded', result: setup({ commandOk: true, outputTail: 'done' }) },
    { name: 'was not run', result: setup({ commandOk: null }) },
  ])('says nothing about a setup that $name', ({ result }) => {
    const { container } = render(
      <IsolationNotice outcome={outcome({ setup: { 'wt-1': result } })} onDismiss={vi.fn()} />,
    );

    expect(container).toBeEmptyDOMElement();
  });

  it('names a failed setup by its id when the copy is not among the listed ones', () => {
    render(
      <IsolationNotice
        outcome={outcome({ worktrees: [], setup: { 'wt-9': setup({ commandOk: false }) } })}
        onDismiss={vi.fn()}
      />,
    );

    expect(screen.getByText('The setup command for wt-9 did not finish successfully.')).toBeInTheDocument();
  });

  it('lists two repositories that share a folder name as two lines, without a duplicate-key warning', () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    render(
      <IsolationNotice
        outcome={outcome({ uncommittedInSource: { '/work/client/api': 2, '/work/server/api': 2 } })}
        onDismiss={vi.fn()}
      />,
    );

    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    expect(errors).not.toHaveBeenCalled();
  });

  it('can be dismissed', () => {
    const onDismiss = vi.fn();
    render(
      <IsolationNotice outcome={outcome({ skipped: [skipped('/work/docs', 'no-commits')] })} onDismiss={onDismiss} />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));

    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});
