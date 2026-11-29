import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { WORKSPACE_PICKER_RECENT_KEY, getRecentDirectoryPaths } from '@/lib/directoryBrowseRecent';

import { AgentFolderField } from '../AgentFolderField';

const bridge = vi.hoisted(() => ({ desktop: false, pick: vi.fn() }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('@/lib/desktopBridge', () => ({
  desktopBridge: { isDesktop: () => bridge.desktop, openDirectoryPicker: bridge.pick },
}));

function setup(folder: string | null = null) {
  const onConfirm = vi.fn();
  render(<AgentFolderField folder={folder} agent="gemini" onConfirm={onConfirm} />);
  return { onConfirm, user: userEvent.setup() };
}

const showButton = () => screen.getByRole('button', { name: 'Show conversations' });
const pathBox = () => screen.getByLabelText('Project folder');

beforeEach(() => {
  localStorage.clear();
  bridge.desktop = false;
  bridge.pick.mockReset();
});

describe('AgentFolderField', () => {
  it('says why a folder is asked for, naming the agent', () => {
    setup();

    expect(
      screen.getByText('gemini keeps its conversations by folder. Choose the folder you worked in.'),
    ).toBeVisible();
  });

  it('starts from the folder already chosen', () => {
    setup('/work/api');

    expect(pathBox()).toHaveValue('/work/api');
  });

  it('waits for something to be typed', async () => {
    const { onConfirm, user } = setup();

    expect(showButton()).toBeDisabled();
    await user.type(pathBox(), '   {Enter}');

    expect(showButton()).toBeDisabled();
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it('confirms the folder typed, without the spaces around it, and remembers it', async () => {
    const { onConfirm, user } = setup();

    await user.type(pathBox(), '  /work/api  ');
    await user.click(showButton());

    expect(onConfirm).toHaveBeenCalledExactlyOnceWith('/work/api');
    expect(getRecentDirectoryPaths(WORKSPACE_PICKER_RECENT_KEY)).toEqual(['/work/api']);
    expect(pathBox()).toHaveValue('/work/api');
  });

  it('confirms on Enter', async () => {
    const { onConfirm, user } = setup();

    await user.type(pathBox(), '/work/api{Enter}');

    expect(onConfirm).toHaveBeenCalledExactlyOnceWith('/work/api');
  });

  it('offers the folders chosen before, shortened, and confirms the one that is clicked', async () => {
    localStorage.setItem(WORKSPACE_PICKER_RECENT_KEY, JSON.stringify(['/Users/me/api', '/work/web']));
    const { onConfirm, user } = setup();

    const recent = screen.getByRole('list', { name: 'Recent folders' });
    expect(recent).toHaveTextContent('~/api');
    expect(recent).toHaveTextContent('/work/web');

    await user.click(screen.getByRole('button', { name: '~/api' }));

    expect(onConfirm).toHaveBeenCalledExactlyOnceWith('/Users/me/api');
    expect(pathBox()).toHaveValue('/Users/me/api');
    expect(getRecentDirectoryPaths(WORKSPACE_PICKER_RECENT_KEY)).toEqual(['/Users/me/api', '/work/web']);
  });

  it('shows no list of recent folders when there are none', () => {
    setup();

    expect(screen.queryByRole('list', { name: 'Recent folders' })).not.toBeInTheDocument();
  });

  it('has no native folder dialog outside the desktop app', () => {
    setup();

    expect(screen.queryByRole('button', { name: 'Choose folder' })).not.toBeInTheDocument();
  });

  it('confirms the folder picked in the native dialog, which opens at the folder typed', async () => {
    bridge.desktop = true;
    bridge.pick.mockResolvedValue('/picked/api');
    const { onConfirm, user } = setup('/work/api');

    await user.click(screen.getByRole('button', { name: 'Choose folder' }));

    await waitFor(() => expect(onConfirm).toHaveBeenCalledExactlyOnceWith('/picked/api'));
    expect(bridge.pick).toHaveBeenCalledWith({ title: 'Choose folder', defaultPath: '/work/api' });
    expect(pathBox()).toHaveValue('/picked/api');
  });

  it('does nothing when the native dialog is closed without a choice', async () => {
    bridge.desktop = true;
    bridge.pick.mockResolvedValue(null);
    const { onConfirm, user } = setup();

    await user.click(screen.getByRole('button', { name: 'Choose folder' }));

    await waitFor(() => expect(bridge.pick).toHaveBeenCalledWith({ title: 'Choose folder', defaultPath: undefined }));
    expect(onConfirm).not.toHaveBeenCalled();
  });
});
