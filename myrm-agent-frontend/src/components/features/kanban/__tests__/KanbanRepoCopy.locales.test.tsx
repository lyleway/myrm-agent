import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import KanbanRepoFields from '../KanbanRepoFields';
import { KanbanTaskReposSection } from '../KanbanTaskReposSection';

const intl = vi.hoisted(() => ({ locale: 'en' as 'en' | 'zh' }));
vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => intl.locale));

/** What a person reads in each interface language; a missing key would show here as a raw key path instead. */
const COPY = {
  en: {
    title: 'Repositories (3)',
    boardFolder: "The board's working folder",
    branchHint: 'Each repository works on its own feat/x worktree.',
    workingFolder: 'Working folder (optional, defaults to the board folder)',
    show: '+ Add more repositories',
    hide: 'Hide repositories',
    list: 'One folder per line',
    needFolder: 'Set a working folder first, or give this board a default folder.',
  },
  zh: {
    title: '横跨的仓库（3）',
    boardFolder: '看板的工作目录',
    branchHint: '每个仓库各自在一个 feat/x 工作树里工作。',
    workingFolder: '工作目录（可选，默认用看板的目录）',
    show: '+ 添加更多仓库',
    hide: '收起仓库',
    list: '每行一个文件夹',
    needFolder: '请先填写工作目录，或先为看板设置默认目录。',
  },
} as const;

describe.each(['en', 'zh'] as const)('repository copy in %s', (locale) => {
  const copy = COPY[locale];

  it('words the repositories block of the drawer', () => {
    intl.locale = locale;
    render(
      <KanbanTaskReposSection
        task={{ workspace_path: null, extra_repos: ['/work/web', '/work/docs'], branch: 'feat/x' }}
      />,
    );

    expect(screen.getByRole('heading').textContent).toBe(copy.title);
    expect(screen.getByTestId('kanban-task-repos-working-folder').textContent).toBe(copy.boardFolder);
    expect(screen.getByTestId('kanban-task-repos-branch').textContent).toBe(copy.branchHint);
  });

  it('words the working folder, branch and repository fields of the add form', async () => {
    intl.locale = locale;
    const user = userEvent.setup();
    render(
      <KanbanRepoFields
        workingFolder=""
        branch=""
        repos=""
        boardHasWorkingFolder={false}
        onWorkingFolderChange={vi.fn()}
        onBranchChange={vi.fn()}
        onReposChange={vi.fn()}
      />,
    );

    expect(screen.getByTestId('kanban-create-working-folder').getAttribute('placeholder')).toBe(copy.workingFolder);
    expect(screen.getByTestId('kanban-create-repos-toggle').textContent).toBe(copy.show);

    await user.click(screen.getByTestId('kanban-create-repos-toggle'));

    expect(screen.getByTestId('kanban-create-repos-toggle').textContent).toBe(copy.hide);
    expect(screen.getByTestId('kanban-create-repos').getAttribute('placeholder')).toBe(copy.list);
    expect(screen.getByTestId('kanban-create-repos-needs-folder').textContent).toBe(copy.needFolder);
  });
});
