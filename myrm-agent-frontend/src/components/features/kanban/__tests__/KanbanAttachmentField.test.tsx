import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import KanbanAttachmentField from '../KanbanAttachmentField';
import type { KanbanAttachment } from '../useKanbanAttachmentUpload';

const SHOT: KanbanAttachment = { file_id: 'f1', filename: 'shot.png', content_type: 'image/png' };
const SPEC: KanbanAttachment = { file_id: 'f2', filename: 'spec.pdf', content_type: 'application/pdf' };

function renderField(attachments: KanbanAttachment[] = []) {
  const props = { attachments, onFileChange: vi.fn(), onRemove: vi.fn() };
  render(<KanbanAttachmentField {...props} />);
  return props;
}

describe('KanbanAttachmentField', () => {
  it('offers the file picker and shows no count or labels while nothing is attached', () => {
    renderField();

    expect(screen.getByText('attachFile')).toBeTruthy();
    expect(screen.getByTestId('kanban-create-attachment-input').getAttribute('multiple')).not.toBeNull();
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('hands the picked files to the owner of the upload', () => {
    const props = renderField();

    fireEvent.change(screen.getByTestId('kanban-create-attachment-input'), {
      target: { files: [new File(['x'], 'a.txt')] },
    });

    expect(props.onFileChange).toHaveBeenCalledTimes(1);
  });

  it('shows the count and a labelled chip per attachment, each one removable by name', () => {
    const props = renderField([SHOT, SPEC]);

    expect(screen.getByText('2')).toBeTruthy();
    expect(screen.getByText('shot.png')).toBeTruthy();
    expect(screen.getByText('spec.pdf')).toBeTruthy();
    const removers = screen.getAllByRole('button', { name: 'removeAttachment' });
    expect(removers).toHaveLength(2);

    fireEvent.click(screen.getByTestId('kanban-create-attachment-remove-f2'));
    expect(props.onRemove).toHaveBeenCalledWith('f2');
  });
});
