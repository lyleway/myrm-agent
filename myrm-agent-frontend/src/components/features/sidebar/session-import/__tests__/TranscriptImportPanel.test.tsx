import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { toast } from 'sonner';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { importTranscriptFile, importTranscriptJson, type ImportTranscriptResult } from '@/services/sessionImport';
import { deferred } from '@/test-utils/deferred';

import { TranscriptImportPanel } from '../TranscriptImportPanel';

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/services/sessionImport', () => ({ importTranscriptFile: vi.fn(), importTranscriptJson: vi.fn() }));

const result: ImportTranscriptResult = {
  ok: true,
  chat_id: 'chat-1',
  title: 'Pasted talk',
  turns_count: 3,
  source_platform: 'claude',
  raw_tokens_estimate: 100,
  clean_tokens_estimate: 60,
  reduction_ratio: 0.4,
};

const sessionFile = (name = 'session.jsonl') => new File(['{"type":"user"}'], name, { type: 'application/json' });

function setup(mode: 'upload' | 'paste') {
  const onImported = vi.fn();
  const onCancel = vi.fn();
  const view = render(<TranscriptImportPanel mode={mode} onImported={onImported} onCancel={onCancel} />);
  return { onImported, onCancel, user: userEvent.setup(), ...view };
}

const submit = () => screen.getByTestId('import-submit-btn');
const fileInput = () => screen.getByTestId('import-file-input');

beforeEach(() => {
  vi.mocked(importTranscriptFile).mockReset();
  vi.mocked(importTranscriptJson).mockReset();
  vi.mocked(toast.success).mockReset();
  vi.mocked(toast.error).mockReset();
});

describe('a session file', () => {
  it('waits for a file before it offers to import', () => {
    setup('upload');

    expect(screen.getByText('Click or drop a session file here (.json / .jsonl)')).toBeVisible();
    expect(screen.getByText('Session files saved by Claude Code or Hermes Agent')).toBeVisible();
    expect(submit()).toBeDisabled();
  });

  it('shows the file that was chosen and imports it', async () => {
    vi.mocked(importTranscriptFile).mockResolvedValue(result);
    const { onImported, user } = setup('upload');
    const file = sessionFile();

    await user.upload(fileInput(), file);

    expect(screen.getByText('session.jsonl')).toBeVisible();
    expect(screen.getByText(/Click to choose another file/)).toBeVisible();
    await user.click(submit());

    await waitFor(() => expect(onImported).toHaveBeenCalledTimes(1));
    expect(importTranscriptFile).toHaveBeenCalledExactlyOnceWith(file);
    expect(onImported).toHaveBeenCalledWith({ kind: 'transcript', title: 'Pasted talk', chatId: 'chat-1', rounds: 3 });
    expect(toast.success).toHaveBeenCalledWith('Brought in 3 rounds of conversation');
  });

  it('takes a file dropped on the box, whatever the case of its extension', () => {
    setup('upload');
    const box = screen.getByText('Click or drop a session file here (.json / .jsonl)').closest('button') as HTMLElement;

    fireEvent.drop(box, { dataTransfer: { files: [sessionFile('LOG.JSONL')] } });

    expect(screen.getByText('LOG.JSONL')).toBeVisible();
    expect(submit()).toBeEnabled();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('refuses a file that is not a session file, and keeps the one already chosen', async () => {
    const { user } = setup('upload');
    await user.upload(fileInput(), sessionFile('first.json'));
    const box = screen.getByText('first.json').closest('button') as HTMLElement;

    fireEvent.drop(box, { dataTransfer: { files: [sessionFile('notes.txt')] } });

    expect(toast.error).toHaveBeenCalledWith('Please choose a .json or .jsonl session file');
    expect(screen.getByText('first.json')).toBeVisible();
  });

  it('ignores a drop that carries no file', () => {
    setup('upload');
    const box = screen.getByText('Click or drop a session file here (.json / .jsonl)').closest('button') as HTMLElement;

    fireEvent.drop(box, { dataTransfer: { files: [] } });

    expect(toast.error).not.toHaveBeenCalled();
    expect(submit()).toBeDisabled();
  });

  it("says what went wrong in the server's own words when the file could not be brought in", async () => {
    vi.mocked(importTranscriptFile).mockRejectedValue(new Error('The file is not a session'));
    const { onImported, user } = setup('upload');
    await user.upload(fileInput(), sessionFile());

    await user.click(submit());

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('The file is not a session'));
    expect(onImported).not.toHaveBeenCalled();
    expect(submit()).toBeEnabled();
  });

  it('uses a plain sentence when the failure carries no message', async () => {
    vi.mocked(importTranscriptFile).mockRejectedValue('boom');
    const { user } = setup('upload');
    await user.upload(fileInput(), sessionFile());

    await user.click(submit());

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Couldn't bring the conversation in"));
  });

  it('holds both buttons while the file is on its way', async () => {
    const answer = deferred<ImportTranscriptResult>();
    vi.mocked(importTranscriptFile).mockReturnValue(answer.promise);
    const { user } = setup('upload');
    await user.upload(fileInput(), sessionFile());

    await user.click(submit());

    expect(submit()).toBeDisabled();
    expect(submit()).toHaveTextContent('Importing...');
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    answer.resolve(result);
    await waitFor(() => expect(submit()).toHaveTextContent('Import'));
  });
});

describe('pasted text', () => {
  it('waits for some text before it offers to import', async () => {
    const { user } = setup('paste');

    expect(submit()).toBeDisabled();
    await user.type(screen.getByTestId('import-paste-textarea'), '   ');

    expect(submit()).toBeDisabled();
  });

  it('imports the text as it was pasted', async () => {
    vi.mocked(importTranscriptJson).mockResolvedValue(result);
    const { onImported, user } = setup('paste');

    await user.click(screen.getByTestId('import-paste-textarea'));
    await user.paste('{"type":"user"}');
    await user.click(submit());

    await waitFor(() => expect(onImported).toHaveBeenCalledTimes(1));
    expect(importTranscriptJson).toHaveBeenCalledExactlyOnceWith({ raw_content: '{"type":"user"}' });
    expect(onImported).toHaveBeenCalledWith({ kind: 'transcript', title: 'Pasted talk', chatId: 'chat-1', rounds: 3 });
  });

  it('says what went wrong when the text could not be brought in', async () => {
    vi.mocked(importTranscriptJson).mockRejectedValue(new Error('No turns found'));
    const { user } = setup('paste');
    await user.type(screen.getByTestId('import-paste-textarea'), 'hello');

    await user.click(submit());

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('No turns found'));
  });

  it('keeps the text and the file apart, each for when the user comes back to it', async () => {
    const { user, rerender, onImported, onCancel } = setup('upload');
    await user.upload(fileInput(), sessionFile());

    rerender(<TranscriptImportPanel mode="paste" onImported={onImported} onCancel={onCancel} />);
    await user.type(screen.getByTestId('import-paste-textarea'), 'hello');
    rerender(<TranscriptImportPanel mode="upload" onImported={onImported} onCancel={onCancel} />);

    expect(screen.getByText('session.jsonl')).toBeVisible();
    rerender(<TranscriptImportPanel mode="paste" onImported={onImported} onCancel={onCancel} />);
    expect(screen.getByTestId('import-paste-textarea')).toHaveValue('hello');
  });
});

describe('leaving', () => {
  it('can be cancelled', async () => {
    const { onCancel, user } = setup('paste');

    await user.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
