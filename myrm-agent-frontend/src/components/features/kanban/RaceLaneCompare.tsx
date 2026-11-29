/**
 * [INPUT]
 * - @/services/kanban::raceLaneChanges, raceLaneFile (POS: 车道相对目标分支的改动文件与两侧内容)
 * - @/components/features/artifacts/renderers/DiffPreview (POS: 文件差异视图，选中文件时才加载)
 *
 * [OUTPUT]
 * - RaceLaneCompare (default): 一条车道的「改动」折叠面板：文件清单，点开某个文件看车道与目标分支的差异
 *
 * [POS]
 * 赛马面板里比较车道产出的部分；展开时才请求改动清单，选中文件时才加载差异视图。
 */
'use client';

import { useEffect, useState } from 'react';
import { cn } from '@/lib/utils/classnameUtils';
import { raceLaneChanges, raceLaneFile, type RaceLane, type RaceLaneFile } from '@/services/kanban';

function languageForPath(path: string): string {
  const ext = path.split('.').pop()?.toLowerCase() ?? '';
  if (['ts', 'tsx', 'js', 'jsx', 'py', 'go', 'rs', 'java', 'json', 'yaml', 'yml', 'md', 'css', 'html'].includes(ext)) {
    return ext === 'tsx' || ext === 'jsx' ? 'typescript' : ext;
  }
  return 'plaintext';
}

export default function RaceLaneCompare({
  boardId,
  parentTaskId,
  lane,
  t,
}: {
  boardId: string;
  parentTaskId: string;
  lane: RaceLane;
  t: (key: string, values?: Record<string, string | number>) => string;
}) {
  const [open, setOpen] = useState(false);
  const [files, setFiles] = useState<{ path: string; additions: number; deletions: number }[] | null>(null);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [file, setFile] = useState<RaceLaneFile | null>(null);
  const [DiffView, setDiffView] = useState<React.ComponentType<{
    currentContent: string;
    versions: { versionId: string; versionNumber: number; content: string; createdAt: string }[];
    viewingVersionIndex: number;
    language?: string;
  }> | null>(null);

  useEffect(() => {
    if (!open || files !== null) {
      return;
    }
    let cancelled = false;
    Promise.resolve(raceLaneChanges(boardId, parentTaskId, lane.task_id))
      .then((res) => {
        if (!cancelled) {
          setFiles(res.files);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setFiles([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [open, files, boardId, parentTaskId, lane.task_id]);

  const handleSelectFile = async (path: string) => {
    setSelectedPath(path);
    setFile(null);
    try {
      const res = await Promise.resolve(raceLaneFile(boardId, parentTaskId, lane.task_id, path));
      setFile(res);
      if (!DiffView) {
        const mod = await import('@/components/features/artifacts/renderers/DiffPreview');
        setDiffView(() => mod.default);
      }
    } catch {
      setFile(null);
    }
  };

  return (
    <details className="mt-1.5" onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary className="text-[11px] text-primary cursor-pointer">{t('raceChanges')}</summary>
      {open && files === null && <p className="text-[11px] text-muted-foreground mt-1">{t('loading')}</p>}
      {open && files !== null && files.length === 0 && (
        <p className="text-[11px] text-muted-foreground mt-1">{t('raceChangesEmpty')}</p>
      )}
      {open && files !== null && files.length > 0 && (
        <div className="mt-1 space-y-1">
          {files.map((f) => (
            <button
              key={f.path}
              type="button"
              onClick={() => handleSelectFile(f.path)}
              className={cn(
                'block w-full text-left text-[11px] px-2 py-1 rounded-md border border-border truncate',
                selectedPath === f.path ? 'bg-primary/10 border-primary' : '',
              )}
            >
              <span className="text-green-600 dark:text-green-400">+{f.additions}</span>{' '}
              <span className="text-red-600 dark:text-red-400">-{f.deletions}</span>{' '}
              <span className="font-mono">{f.path}</span>
            </button>
          ))}
          {selectedPath && file && DiffView && (
            <div className="h-72 mt-1">
              <DiffView
                currentContent={file.lane_content}
                versions={[
                  { versionId: 'target', versionNumber: 1, content: file.target_content, createdAt: '' },
                  { versionId: 'lane', versionNumber: 2, content: file.lane_content, createdAt: '' },
                ]}
                viewingVersionIndex={-1}
                language={languageForPath(file.path)}
              />
            </div>
          )}
        </div>
      )}
    </details>
  );
}
