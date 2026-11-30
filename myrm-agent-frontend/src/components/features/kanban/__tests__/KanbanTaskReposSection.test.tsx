import { describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { KanbanTaskReposSection } from '../KanbanTaskReposSection';

describe('KanbanTaskReposSection', () => {
  it('shows nothing for a task that works in one repository', () => {
    const { container } = render(<KanbanTaskReposSection task={{ workspace_path: '/work/api', branch: 'feat/x' }} />);
    expect(container.firstChild).toBeNull();

    const { container: empty } = render(
      <KanbanTaskReposSection task={{ workspace_path: '/work/api', extra_repos: [], branch: null }} />,
    );
    expect(empty.firstChild).toBeNull();
  });

  it('lists the working folder first and the further repositories after it, in the order given', () => {
    render(
      <KanbanTaskReposSection
        task={{ workspace_path: '/work/api', extra_repos: ['/work/web', '/work/docs'], branch: null }}
      />,
    );

    const rows = within(screen.getByTestId('kanban-task-repos')).getAllByRole('listitem');
    expect(rows.map((row) => row.textContent)).toEqual(['/work/api', '/work/web', '/work/docs']);
    expect(rows[0]).toBe(screen.getByTestId('kanban-task-repos-working-folder'));
    expect(screen.getByRole('heading').textContent).toBe('reposTitle');
  });

  it('says the board folder is the working folder when the task has none of its own', () => {
    render(<KanbanTaskReposSection task={{ workspace_path: null, extra_repos: ['/work/web'], branch: null }} />);

    expect(screen.getByTestId('kanban-task-repos-working-folder').textContent).toBe('reposBoardFolder');
    expect(screen.getByText('/work/web')).toBeTruthy();
  });

  it('explains the per-repository worktree only when the task has a branch', () => {
    const { rerender } = render(
      <KanbanTaskReposSection task={{ workspace_path: '/work/api', extra_repos: ['/work/web'], branch: null }} />,
    );
    expect(screen.queryByTestId('kanban-task-repos-branch')).toBeNull();

    rerender(
      <KanbanTaskReposSection task={{ workspace_path: '/work/api', extra_repos: ['/work/web'], branch: 'feat/x' }} />,
    );
    expect(screen.getByTestId('kanban-task-repos-branch').textContent).toBe('reposBranchHint');
  });
});
