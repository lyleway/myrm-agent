import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import type { WorktreeSetup } from '@/services/sessionWorktreeTypes';
import { deferred } from '@/test-utils/deferred';

import { WorktreeSetupForm } from '../WorktreeSetupForm';

const hoisted = vi.hoisted(() => ({ read: vi.fn(), save: vi.fn() }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('@/services/sessionWorktrees', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/sessionWorktrees')>()),
  getWorktreeSetup: (...args: unknown[]) => hoisted.read(...args),
  saveWorktreeSetup: (...args: unknown[]) => hoisted.save(...args),
}));

const setup = (overrides: Partial<WorktreeSetup> = {}): WorktreeSetup => ({
  copyFiles: ['.env', '.env.local'],
  linkDirectories: ['node_modules'],
  command: 'bun install',
  commandUnavailable: null,
  ...overrides,
});

const toggle = () => screen.getByRole('button', { name: 'How new copies are prepared' });
const copyFiles = () => screen.getByLabelText('Files to copy') as HTMLTextAreaElement;
const linkDirectories = () => screen.getByLabelText('Folders to share') as HTMLTextAreaElement;
const command = () => screen.getByLabelText('Setup command') as HTMLInputElement;
const save = () => screen.getByRole('button', { name: /^(Save|Saving\.\.\.)$/ });

async function openForm() {
  render(<WorktreeSetupForm />);
  fireEvent.click(toggle());
  await screen.findByLabelText('Files to copy');
}

beforeEach(() => {
  vi.resetAllMocks();
  hoisted.read.mockResolvedValue(setup());
  hoisted.save.mockImplementation(async (body: Omit<WorktreeSetup, 'commandUnavailable'>) => ({
    ...body,
    commandUnavailable: null,
  }));
});

describe('WorktreeSetupForm loading', () => {
  it('is folded and asks the server nothing until it is opened', () => {
    render(<WorktreeSetupForm />);

    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByLabelText('Files to copy')).toBeNull();
    expect(hoisted.read).not.toHaveBeenCalled();
  });

  it('shows that it is loading, then the stored settings, one entry per line', async () => {
    const pending = deferred<WorktreeSetup>();
    hoisted.read.mockReturnValue(pending.promise);
    render(<WorktreeSetupForm />);

    fireEvent.click(toggle());
    expect(screen.getByText('Loading settings')).toBeInTheDocument();

    await act(async () => pending.resolve(setup()));

    expect(copyFiles().value).toBe('.env\n.env.local');
    expect(linkDirectories().value).toBe('node_modules');
    expect(command().value).toBe('bun install');
    expect(screen.queryByText('Loading settings')).toBeNull();
    expect(screen.getByText('Runs once in every new copy, with your permissions.')).toBeInTheDocument();
  });

  it('reads the settings once, however often the form is folded and opened', async () => {
    await openForm();

    fireEvent.click(toggle());
    fireEvent.click(toggle());

    expect(screen.getByLabelText('Files to copy')).toBeInTheDocument();
    expect(hoisted.read).toHaveBeenCalledTimes(1);
  });

  it('says the settings could not be read, and asks again when it is opened another time', async () => {
    hoisted.read.mockRejectedValueOnce(new Error('offline'));
    render(<WorktreeSetupForm />);
    fireEvent.click(toggle());
    expect(await screen.findByText('Could not read these settings.')).toBeInTheDocument();
    expect(screen.queryByLabelText('Files to copy')).toBeNull();

    fireEvent.click(toggle());
    fireEvent.click(toggle());

    expect(await screen.findByLabelText('Files to copy')).toBeInTheDocument();
    expect(screen.queryByText('Could not read these settings.')).toBeNull();
    expect(hoisted.read).toHaveBeenCalledTimes(2);
  });

  it('ignores settings that arrive after the form was folded away, and asks again when it is opened', async () => {
    const pending = deferred<WorktreeSetup>();
    hoisted.read.mockReturnValueOnce(pending.promise);
    render(<WorktreeSetupForm />);
    fireEvent.click(toggle());
    fireEvent.click(toggle());

    await act(async () => pending.resolve(setup({ copyFiles: ['late'] })));
    fireEvent.click(toggle());

    expect(await screen.findByLabelText('Files to copy')).toHaveValue('.env\n.env.local');
    expect(hoisted.read).toHaveBeenCalledTimes(2);
  });
});

describe('WorktreeSetupForm saving', () => {
  it('saves one entry per line, without spaces or blank lines, and the command without spaces', async () => {
    await openForm();
    fireEvent.change(copyFiles(), { target: { value: '  .env  \n\n  config/local.json\n   \n' } });
    fireEvent.change(linkDirectories(), { target: { value: 'node_modules\n .venv ' } });
    fireEvent.change(command(), { target: { value: '  bun install --frozen-lockfile ' } });

    fireEvent.click(save());

    expect(await screen.findByText('Saved')).toBeInTheDocument();
    expect(hoisted.save).toHaveBeenCalledExactlyOnceWith({
      copyFiles: ['.env', 'config/local.json'],
      linkDirectories: ['node_modules', '.venv'],
      command: 'bun install --frozen-lockfile',
    });
  });

  it('saves no command when it was cleared', async () => {
    await openForm();
    fireEvent.change(command(), { target: { value: '   ' } });

    fireEvent.click(save());

    await screen.findByText('Saved');
    expect(hoisted.save).toHaveBeenCalledWith(expect.objectContaining({ command: null }));
  });

  it('shows what the server kept, which may differ from what was typed', async () => {
    hoisted.save.mockResolvedValue(setup({ copyFiles: ['.env'], linkDirectories: [], command: null }));
    await openForm();

    fireEvent.click(save());

    await screen.findByText('Saved');
    expect(copyFiles().value).toBe('.env');
    expect(linkDirectories().value).toBe('');
    expect(command().value).toBe('');
  });

  it('is busy while saving, and saves once however often it is pressed', async () => {
    const pending = deferred<WorktreeSetup>();
    hoisted.save.mockReturnValue(pending.promise);
    await openForm();

    fireEvent.click(save());
    fireEvent.click(save());

    expect(save()).toHaveTextContent('Saving...');
    expect(save()).toBeDisabled();
    expect(copyFiles()).toBeDisabled();
    expect(command()).toBeDisabled();
    expect(hoisted.save).toHaveBeenCalledTimes(1);

    await act(async () => pending.resolve(setup()));
    expect(save()).toHaveTextContent('Save');
  });

  it('says in the interface language why saving failed, and does not say it was saved', async () => {
    hoisted.save.mockRejectedValueOnce(new ApiError('English text', 403, [{ field: 'reason', issue: 'remote' }]));
    await openForm();

    fireEvent.click(save());

    expect(await screen.findByRole('alert')).toHaveTextContent('This is not available over a remote connection.');
    expect(screen.queryByText('Saved')).toBeNull();
  });

  it('forgets that it was saved when saving again', async () => {
    await openForm();
    fireEvent.click(save());
    await screen.findByText('Saved');
    const pending = deferred<WorktreeSetup>();
    hoisted.save.mockReturnValue(pending.promise);

    fireEvent.click(save());

    expect(screen.queryByText('Saved')).toBeNull();
    await act(async () => pending.resolve(setup()));
    expect(await screen.findByText('Saved')).toBeInTheDocument();
  });
});

describe('WorktreeSetupForm a connection that may not set the command', () => {
  it.each([
    { reason: 'deployment' as const, note: 'Commands cannot be run in hosted deployments.' },
    { reason: 'remote' as const, note: 'The command can only be changed from the computer this app runs on.' },
  ])('shows it read-only over a $reason connection, saying why', async ({ reason, note }) => {
    hoisted.read.mockResolvedValue(setup({ commandUnavailable: reason }));
    await openForm();

    expect(command()).toBeDisabled();
    expect(command().value).toBe('bun install');
    expect(screen.getByText(note)).toBeInTheDocument();
    expect(copyFiles()).toBeEnabled();
  });

  it('saves the other settings with the stored command unchanged, which the server accepts', async () => {
    hoisted.read.mockResolvedValue(setup({ commandUnavailable: 'remote' }));
    await openForm();
    fireEvent.change(copyFiles(), { target: { value: '.env' } });

    fireEvent.click(save());

    await screen.findByText('Saved');
    expect(hoisted.save).toHaveBeenCalledExactlyOnceWith({
      copyFiles: ['.env'],
      linkDirectories: ['node_modules'],
      command: 'bun install',
    });
  });

  it('sends the stored command back exactly as it was given, even where trimming here would alter it', async () => {
    hoisted.read.mockResolvedValue(setup({ command: '\uFEFFbun install', commandUnavailable: 'remote' }));
    await openForm();

    fireEvent.click(save());

    await screen.findByText('Saved');
    expect(hoisted.save).toHaveBeenCalledWith(expect.objectContaining({ command: '\uFEFFbun install' }));
  });

  it('saves no command when none is stored', async () => {
    hoisted.read.mockResolvedValue(setup({ command: null, commandUnavailable: 'deployment' }));
    await openForm();

    fireEvent.click(save());

    await screen.findByText('Saved');
    expect(hoisted.save).toHaveBeenCalledWith(expect.objectContaining({ command: null }));
  });
});
