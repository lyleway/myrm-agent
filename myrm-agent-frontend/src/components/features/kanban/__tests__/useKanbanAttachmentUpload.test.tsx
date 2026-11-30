import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, renderHook, waitFor } from '@testing-library/react';
import type { ChangeEvent } from 'react';
import { toast } from 'sonner';
import { MAX_ATTACHMENTS, useKanbanAttachmentUpload, type KanbanAttachment } from '../useKanbanAttachmentUpload';

vi.mock('sonner', () => ({ toast: { warning: vi.fn(), error: vi.fn() } }));
vi.mock('@/lib/api', () => ({ getApiUrl: (endpoint: string) => `http://api.test${endpoint}` }));

const fetchMock = vi.fn();

function attachment(id: string): KanbanAttachment {
  return { file_id: id, filename: `${id}.txt`, content_type: 'text/plain' };
}

function uploaded(id: string) {
  return { ok: true, json: async () => attachment(id) };
}

function file(name: string) {
  return new File(['x'], name, { type: 'text/plain' });
}

/** The change event of a file input the user picked `files` in. */
function picked(...files: File[]) {
  const target = { files, value: 'C:\\fakepath\\picked' };
  return { event: { target } as unknown as ChangeEvent<HTMLInputElement>, target };
}

function setup(attachments: KanbanAttachment[] = []) {
  const onAttachmentsChange = vi.fn();
  const hook = renderHook(() => useKanbanAttachmentUpload({ attachments, onAttachmentsChange }));
  return { ...hook, onAttachmentsChange };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('useKanbanAttachmentUpload picking files', () => {
  it('uploads each picked file to the upload endpoint and adds them after the ones already attached', async () => {
    fetchMock.mockResolvedValueOnce(uploaded('f2')).mockResolvedValueOnce(uploaded('f3'));
    const { result, onAttachmentsChange } = setup([attachment('f1')]);
    const { event, target } = picked(file('b.txt'), file('c.txt'));

    await act(async () => result.current.handleFileUpload(event));

    await waitFor(() =>
      expect(onAttachmentsChange).toHaveBeenCalledWith([attachment('f1'), attachment('f2'), attachment('f3')]),
    );
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][0]).toBe('http://api.test/files/upload');
    expect(fetchMock.mock.calls[0][1].method).toBe('POST');
    expect((fetchMock.mock.calls[0][1].body as FormData).get('file')).toBeInstanceOf(File);
    // The input is emptied, so the same file can be picked again after it was removed.
    expect(target.value).toBe('');
  });

  it('keeps the files that went up and says the others failed', async () => {
    fetchMock.mockResolvedValueOnce(uploaded('f1')).mockResolvedValueOnce({ ok: false, status: 500 });
    const { result, onAttachmentsChange } = setup();

    await act(async () => result.current.handleFileUpload(picked(file('a.txt'), file('b.txt')).event));

    await waitFor(() => expect(onAttachmentsChange).toHaveBeenCalledWith([attachment('f1')]));
    expect(toast.error).toHaveBeenCalledWith('attachmentUploadError');
  });

  it('adds nothing when every upload fails', async () => {
    fetchMock.mockRejectedValue(new Error('offline'));
    const { result, onAttachmentsChange } = setup();

    await act(async () => result.current.handleFileUpload(picked(file('a.txt')).event));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('attachmentUploadError'));
    expect(onAttachmentsChange).not.toHaveBeenCalled();
  });

  it('takes only as many files as there is room for and says the limit was reached', async () => {
    fetchMock.mockResolvedValue(uploaded('new'));
    const full = Array.from({ length: MAX_ATTACHMENTS - 1 }, (_, i) => attachment(`f${i}`));
    const { result, onAttachmentsChange } = setup(full);

    await act(async () => result.current.handleFileUpload(picked(file('a.txt'), file('b.txt'), file('c.txt')).event));

    await waitFor(() => expect(onAttachmentsChange).toHaveBeenCalledWith([...full, attachment('new')]));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(toast.warning).toHaveBeenCalledWith('attachmentLimitExceeded');
  });

  it('uploads nothing once the limit is reached', async () => {
    const full = Array.from({ length: MAX_ATTACHMENTS }, (_, i) => attachment(`f${i}`));
    const { result, onAttachmentsChange } = setup(full);

    await act(async () => result.current.handleFileUpload(picked(file('a.txt')).event));

    expect(fetchMock).not.toHaveBeenCalled();
    expect(onAttachmentsChange).not.toHaveBeenCalled();
    expect(toast.warning).toHaveBeenCalledWith('attachmentLimitExceeded');
  });

  it('does nothing when no file was picked', async () => {
    const { result, onAttachmentsChange } = setup();

    await act(async () => result.current.handleFileUpload(picked().event));

    expect(fetchMock).not.toHaveBeenCalled();
    expect(onAttachmentsChange).not.toHaveBeenCalled();
    expect(toast.warning).not.toHaveBeenCalled();
  });
});

describe('useKanbanAttachmentUpload removing', () => {
  it('drops only the attachment asked for', () => {
    const { result, onAttachmentsChange } = setup([attachment('f1'), attachment('f2')]);

    act(() => result.current.removeAttachment('f1'));

    expect(onAttachmentsChange).toHaveBeenCalledWith([attachment('f2')]);
  });
});

describe('useKanbanAttachmentUpload pasting', () => {
  function Form({ onAttachmentsChange }: { onAttachmentsChange: (a: KanbanAttachment[]) => void }) {
    const { formRef } = useKanbanAttachmentUpload({ attachments: [], onAttachmentsChange });
    return (
      <div ref={formRef} data-testid="form">
        <input data-testid="title" />
      </div>
    );
  }

  function paste(target: HTMLElement, items: { kind: string; getAsFile: () => File | null }[]) {
    const event = new Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(event, 'clipboardData', { value: { items } });
    act(() => {
      target.dispatchEvent(event);
    });
    return event;
  }

  it('uploads a file pasted into any field of the form and keeps the browser from also pasting it', async () => {
    fetchMock.mockResolvedValue(uploaded('f1'));
    const onAttachmentsChange = vi.fn();
    const { getByTestId } = render(<Form onAttachmentsChange={onAttachmentsChange} />);

    const event = paste(getByTestId('title'), [
      { kind: 'string', getAsFile: () => null },
      { kind: 'file', getAsFile: () => file('shot.png') },
    ]);

    expect(event.defaultPrevented).toBe(true);
    await waitFor(() => expect(onAttachmentsChange).toHaveBeenCalledWith([attachment('f1')]));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('leaves pasted text to the browser', () => {
    const onAttachmentsChange = vi.fn();
    const { getByTestId } = render(<Form onAttachmentsChange={onAttachmentsChange} />);

    const event = paste(getByTestId('title'), [{ kind: 'string', getAsFile: () => null }]);

    expect(event.defaultPrevented).toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('ignores a clipboard file the browser cannot hand over', () => {
    const { getByTestId } = render(<Form onAttachmentsChange={vi.fn()} />);

    const event = paste(getByTestId('title'), [{ kind: 'file', getAsFile: () => null }]);

    expect(event.defaultPrevented).toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
