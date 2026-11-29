import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import type { PullRequest } from '@/services/sessionWorktreeTypes';

import { PullRequestDialog } from '../PullRequestDialog';
import { worktree, worktreeState } from './fixtures';

const hoisted = vi.hoisted(() => ({ open: vi.fn() }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('@/services/sessionWorktrees', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/sessionWorktrees')>()),
  openPullRequest: (...args: unknown[]) => hoisted.open(...args),
}));

const opened: PullRequest = { url: 'https://example.test/acme/api/pull/7', compareUrl: null, reason: null };

function renderDialog(baseBranch: string | null = 'main') {
  const onClose = vi.fn();
  render(
    <PullRequestDialog
      open
      chatId="chat-1"
      state={worktreeState({ worktree: worktree({ baseBranch }), commits: 2 })}
      onClose={onClose}
    />,
  );
  return { onClose };
}

const title = () => screen.getByLabelText('Title');
const body = () => screen.getByLabelText('Description');
const base = () => screen.getByLabelText('Merge into');
// The dialog's own cross is also named Close; the answer button is the one without an icon.
const closeButton = () =>
  screen.getAllByRole('button', { name: 'Close' }).find((candidate) => !candidate.querySelector('svg')) as HTMLElement;
const submit = () => screen.getByRole('button', { name: /^Open(ing\.\.\.| pull request)$/ });

beforeEach(() => {
  vi.resetAllMocks();
  hoisted.open.mockResolvedValue(opened);
});

describe('PullRequestDialog the form', () => {
  it('names the branch to be merged and starts from the branch the copy came from', () => {
    renderDialog('release');

    expect(screen.getByText('Ask for myrm/chat-1 to be merged into another branch.')).toBeInTheDocument();
    expect(base()).toHaveValue('release');
  });

  it('leaves the target empty for a copy that came from no branch, so the remote default is used', () => {
    renderDialog(null);

    expect(base()).toHaveValue('');
  });

  it('cannot be sent without a title, nor with one of only spaces', () => {
    renderDialog();
    expect(submit()).toBeDisabled();

    fireEvent.change(title(), { target: { value: '   ' } });
    expect(submit()).toBeDisabled();

    fireEvent.change(title(), { target: { value: 'Fix the parser' } });
    expect(submit()).toBeEnabled();
  });

  it('sends the title, description and target without the spaces around them', async () => {
    renderDialog();
    fireEvent.change(title(), { target: { value: '  Fix the parser ' } });
    fireEvent.change(body(), { target: { value: ' It handles quotes now. ' } });
    fireEvent.change(base(), { target: { value: ' develop ' } });

    fireEvent.click(submit());

    await screen.findByText('The pull request is open.');
    expect(hoisted.open).toHaveBeenCalledExactlyOnceWith('chat-1', 'wt-1', {
      title: 'Fix the parser',
      body: 'It handles quotes now.',
      base: 'develop',
    });
  });

  it('sends no target when it was cleared', async () => {
    renderDialog();
    fireEvent.change(title(), { target: { value: 'Fix' } });
    fireEvent.change(base(), { target: { value: '  ' } });

    fireEvent.click(submit());

    await screen.findByText('The pull request is open.');
    expect(hoisted.open).toHaveBeenCalledWith('chat-1', 'wt-1', { title: 'Fix', body: '', base: null });
  });

  it('says in the interface language why it failed and keeps what was typed', async () => {
    hoisted.open.mockRejectedValue(new ApiError('English text', 409, [{ field: 'reason', issue: 'pr-exists' }]));
    renderDialog();
    fireEvent.change(title(), { target: { value: 'Fix' } });

    fireEvent.click(submit());

    expect(await screen.findByRole('alert')).toHaveTextContent('A pull request for this branch already exists.');
    expect(title()).toHaveValue('Fix');
    expect(submit()).toBeEnabled();
  });
});

describe('PullRequestDialog the outcome', () => {
  const send = async () => {
    fireEvent.change(title(), { target: { value: 'Fix' } });
    fireEvent.click(submit());
  };

  it('links to the pull request that was opened, in a new tab that cannot reach back', async () => {
    renderDialog();

    await send();

    const link = await screen.findByRole('link', { name: 'View pull request' });
    expect(link).toHaveAttribute('href', 'https://example.test/acme/api/pull/7');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link.getAttribute('rel')).toContain('noopener');
    expect(screen.queryByLabelText('Title')).toBeNull();
    expect(closeButton()).toBeInTheDocument();
  });

  it('says why none was opened and links to the website form, so the pushed branch is not a dead end', async () => {
    hoisted.open.mockResolvedValue({
      url: null,
      compareUrl: 'https://example.test/acme/api/compare/main...myrm/chat-1',
      reason: 'gh-missing',
    } satisfies PullRequest);
    renderDialog();

    await send();

    expect(await screen.findByText('Install the GitHub CLI (gh) to open pull requests from here.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open the form on the website' })).toHaveAttribute(
      'href',
      'https://example.test/acme/api/compare/main...myrm/chat-1',
    );
    expect(screen.queryByRole('link', { name: 'View pull request' })).toBeNull();
  });

  it('says it could not be opened when the server gave no reason, and offers no link it does not have', async () => {
    hoisted.open.mockResolvedValue({ url: null, compareUrl: null, reason: null } satisfies PullRequest);
    renderDialog();

    await send();

    expect(await screen.findByText('The pull request could not be opened.')).toBeInTheDocument();
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.queryByText('Open the form on the website')).toBeNull();
  });

  it('closes from Close, and shows the form again when it is opened another time', async () => {
    const { onClose } = renderDialog();
    await send();
    await screen.findByText('The pull request is open.');

    fireEvent.click(closeButton());

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText('Title')).toBeInTheDocument();
  });
});
