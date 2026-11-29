/**
 * [INPUT]
 * - @/services/kanban::KanbanTask (POS: 任务的工作目录、分支与其余仓库)
 * - next-intl::useTranslations (POS: 国际化翻译)
 *
 * [OUTPUT]
 * - KanbanTaskReposSection: 任务抽屉里「横跨的仓库」区块；任务只在一个仓库里工作时不渲染
 *
 * [POS]
 * 横跨多个仓库的任务在抽屉里列出它写入的每个文件夹：工作目录排第一（没有自己的工作目录则标明用看板的默认目录），
 * 其余仓库依次在后；设了分支时说明每个仓库各自开一个以它命名的工作树。只读：仓库在创建任务时定下，运行中不改。
 */
'use client';

import { FolderGit2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import type { KanbanTask } from '@/services/kanban';

interface KanbanTaskReposSectionProps {
  task: Pick<KanbanTask, 'workspace_path' | 'extra_repos' | 'branch'>;
}

export function KanbanTaskReposSection({ task }: KanbanTaskReposSectionProps) {
  const t = useTranslations('kanban');
  const extras = task.extra_repos ?? [];
  if (extras.length === 0) {
    return null;
  }

  return (
    <section data-testid="kanban-task-repos">
      <h4 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground mb-1.5">
        {t('reposTitle', { count: extras.length + 1 })}
      </h4>
      <ul className="space-y-1">
        <li className="flex items-center gap-1.5 min-w-0 text-xs" data-testid="kanban-task-repos-working-folder">
          <FolderGit2 className="w-3.5 h-3.5 shrink-0 text-primary" />
          {task.workspace_path ? (
            <span className="font-mono truncate" title={task.workspace_path}>
              {task.workspace_path}
            </span>
          ) : (
            <span className="text-muted-foreground">{t('reposBoardFolder')}</span>
          )}
        </li>
        {extras.map((repo) => (
          <li key={repo} className="flex items-center gap-1.5 min-w-0 text-xs">
            <FolderGit2 className="w-3.5 h-3.5 shrink-0 text-muted-foreground" />
            <span className="font-mono truncate" title={repo}>
              {repo}
            </span>
          </li>
        ))}
      </ul>
      {task.branch && (
        <p className="mt-1.5 text-[10px] text-muted-foreground" data-testid="kanban-task-repos-branch">
          {t('reposBranchHint', { branch: task.branch })}
        </p>
      )}
    </section>
  );
}
