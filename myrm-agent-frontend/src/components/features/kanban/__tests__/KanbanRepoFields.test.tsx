import type { ComponentProps } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import KanbanRepoFields from '../KanbanRepoFields';

type Props = ComponentProps<typeof KanbanRepoFields>;

function renderFields(overrides: Partial<Props> = {}) {
  const props: Props = {
    workingFolder: '',
    branch: '',
    repos: '',
    boardHasWorkingFolder: true,
    onWorkingFolderChange: vi.fn(),
    onBranchChange: vi.fn(),
    onReposChange: vi.fn(),
    ...overrides,
  };
  render(<KanbanRepoFields {...props} />);
  return props;
}

describe('KanbanRepoFields', () => {
  it('reports what is typed in the working folder and the branch', () => {
    const props = renderFields();

    fireEvent.change(screen.getByTestId('kanban-create-working-folder'), { target: { value: '/work/api' } });
    fireEvent.change(screen.getByPlaceholderText('branchPlaceholder'), { target: { value: 'feat/login' } });

    expect(props.onWorkingFolderChange).toHaveBeenCalledWith('/work/api');
    expect(props.onBranchChange).toHaveBeenCalledWith('feat/login');
  });

  it('keeps the list of further repositories out of the way until it is asked for', () => {
    renderFields();

    expect(screen.queryByTestId('kanban-create-repos')).toBeNull();
    expect(screen.getByTestId('kanban-create-repos-toggle').textContent).toBe('+ showRepos');
  });

  it('opens the list, reports edits to it and folds it away again', async () => {
    const user = userEvent.setup();
    const props = renderFields();

    await user.click(screen.getByTestId('kanban-create-repos-toggle'));
    const list = screen.getByTestId('kanban-create-repos') as HTMLTextAreaElement;
    expect(list.disabled).toBe(false);
    expect(screen.getByTestId('kanban-create-repos-toggle').textContent).toBe('hideRepos');
    fireEvent.change(list, { target: { value: '/work/web' } });
    expect(props.onReposChange).toHaveBeenCalledWith('/work/web');

    await user.click(screen.getByTestId('kanban-create-repos-toggle'));
    expect(screen.queryByTestId('kanban-create-repos')).toBeNull();
  });

  it('counts the repositories already listed while the list is folded away', async () => {
    const user = userEvent.setup();
    renderFields({ repos: '/work/web\n\n  \n/work/docs\n' });

    expect(screen.getByTestId('kanban-create-repos-toggle').textContent).toBe('+ showRepos2');

    await user.click(screen.getByTestId('kanban-create-repos-toggle'));
    expect(screen.getByTestId('kanban-create-repos-toggle').textContent).toBe('hideRepos');
  });

  it('does not take further repositories while there is no folder for them to come in addition to', async () => {
    const user = userEvent.setup();
    renderFields({ boardHasWorkingFolder: false, workingFolder: '   ' });

    await user.click(screen.getByTestId('kanban-create-repos-toggle'));

    expect((screen.getByTestId('kanban-create-repos') as HTMLTextAreaElement).disabled).toBe(true);
    expect(screen.getByTestId('kanban-create-repos-needs-folder').textContent).toBe('reposNeedFolder');
  });

  it.each([
    ['the board has a default working folder', { boardHasWorkingFolder: true, workingFolder: '' }],
    ['the task names its own working folder', { boardHasWorkingFolder: false, workingFolder: '/work/api' }],
  ])('takes further repositories when %s', async (_name, overrides) => {
    const user = userEvent.setup();
    renderFields(overrides);

    await user.click(screen.getByTestId('kanban-create-repos-toggle'));

    expect((screen.getByTestId('kanban-create-repos') as HTMLTextAreaElement).disabled).toBe(false);
    expect(screen.queryByTestId('kanban-create-repos-needs-folder')).toBeNull();
  });
});
