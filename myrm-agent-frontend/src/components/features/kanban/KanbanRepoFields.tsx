/**
 * [INPUT]
 * - @/lib/kanban/kanbanRepos::parseRepoLines (POS: 一行一个文件夹的文本拆成列表)
 * - next-intl::useTranslations (POS: 国际化翻译)
 *
 * [OUTPUT]
 * - KanbanRepoFields (default): 新增任务时的工作目录、分支与其余仓库输入
 *
 * [POS]
 * 任务在哪些仓库里工作的输入区：工作目录（留空用看板的默认目录）、分支（每个仓库各自开一个以它命名的工作树），
 * 以及横跨的其余仓库（一行一个文件夹）。其余仓库是在工作目录之外追加的，所以工作目录和看板默认目录都没有时不可填。
 */
'use client';

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { parseRepoLines } from '@/lib/kanban/kanbanRepos';

export interface KanbanRepoFieldsProps {
  workingFolder: string;
  branch: string;
  repos: string;
  /** The board has a default working folder, which a task without a folder of its own works in. */
  boardHasWorkingFolder: boolean;
  onWorkingFolderChange: (value: string) => void;
  onBranchChange: (value: string) => void;
  onReposChange: (value: string) => void;
}

const INPUT_CLASS = 'text-xs px-2 py-1 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary';

export default function KanbanRepoFields({
  workingFolder,
  branch,
  repos,
  boardHasWorkingFolder,
  onWorkingFolderChange,
  onBranchChange,
  onReposChange,
}: KanbanRepoFieldsProps) {
  const t = useTranslations('kanban');
  const [showRepos, setShowRepos] = useState(false);
  const canAddRepos = boardHasWorkingFolder || workingFolder.trim() !== '';
  const repoCount = parseRepoLines(repos).length;

  return (
    <>
      <input
        value={workingFolder}
        onChange={(e) => onWorkingFolderChange(e.target.value)}
        placeholder={t('workingFolderPlaceholder')}
        className={INPUT_CLASS}
        data-testid="kanban-create-working-folder"
      />
      <input
        value={branch}
        onChange={(e) => onBranchChange(e.target.value)}
        placeholder={t('branchPlaceholder')}
        className={INPUT_CLASS}
      />
      <div>
        <button
          type="button"
          onClick={() => setShowRepos((shown) => !shown)}
          className="text-[10px] text-primary/70 hover:text-primary transition-colors"
          data-testid="kanban-create-repos-toggle"
        >
          {showRepos ? t('hideRepos') : `+ ${t('showRepos')}`}
          {repoCount > 0 && !showRepos && (
            <span className="ml-1 px-1 py-0.5 rounded bg-primary/10 text-primary">{repoCount}</span>
          )}
        </button>
        {showRepos && (
          <>
            <textarea
              value={repos}
              onChange={(e) => onReposChange(e.target.value)}
              placeholder={t('reposPlaceholder')}
              disabled={!canAddRepos}
              rows={3}
              className="mt-1 w-full text-xs font-mono px-2 py-1.5 rounded border bg-background focus:outline-none focus:ring-1 focus:ring-primary resize-none disabled:opacity-50"
              data-testid="kanban-create-repos"
            />
            {!canAddRepos && (
              <p className="mt-1 text-[10px] text-muted-foreground" data-testid="kanban-create-repos-needs-folder">
                {t('reposNeedFolder')}
              </p>
            )}
          </>
        )}
      </div>
    </>
  );
}
