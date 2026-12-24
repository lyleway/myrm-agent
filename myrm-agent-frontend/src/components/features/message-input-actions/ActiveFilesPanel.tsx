'use client';

/**
 * [INPUT] useChatStore::messages/loading/workspaceDir (POS: 会话与工具进度状态);
 *   useArtifactPortalStore (POS: Artifact 门户与内容);
 *   ./activeFiles::collectActiveFiles (POS: 进度步骤归并为文件列表);
 *   SSE 经 messageStreamHandler 写入 progressSteps 与 FILE_DIFF 附加的 diff。
 * [OUTPUT] 当前轮次活动文件筹码；有 diff 时可无 workspaceDir 直接打开 Diff Artifact；无 diff 时预览走 `/files/browse/content`，可在仅有 `chatId` 时由服务端解析 workspace（无需客户端先同步 workspace_dir）。同名文件多路径合并时（规则在 `./activeFiles`）优先保留「更完整」的 unified diff（同时含 +/- 行优先于仅含 + 的新增片段），避免点到只剩绿色高亮的过期 diff。
 * [POS] 输入区旁的路由面板：把当前轮次工具触及的文件暴露为可预览入口。
 * E2E：筹码根节点使用 data-testid / data-filename / data-diff / data-diff-truncated；Diff 打开前通过 setCachedContent
 * 预填内容与 addTab 对齐，确保 contentLoading 为 false（避免 Skeleton 挡住 Monaco）。
 */
import React, { useMemo } from 'react';
import useChatStore from '@/store/useChatStore';
import useArtifactPortalStore from '@/store/useArtifactPortalStore';
import { FileIconSVG } from './FileIconSVG';
import { collectActiveFiles, formatBytes, type ActiveFile } from './activeFiles';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/primitives/tooltip';
import { useTranslations } from 'next-intl';
import type { Artifact } from '@/store/chat/types';
import { openWorkspaceFileInPortal } from '@/services/deliverable/openWorkspaceFileInPortal';

export default function ActiveFilesPanel() {
  const t = useTranslations('chat.activeFiles');
  const messages = useChatStore((s) => s.messages);
  const isGenerating = useChatStore((s) => s.loading);
  const workspaceDir = useChatStore((s) => s.workspaceDir);
  const chatId = useChatStore((s) => s.chatId);

  const openArtifact = useArtifactPortalStore((s) => s.openArtifact);
  const setCachedContent = useArtifactPortalStore((s) => s.setCachedContent);

  // 只在生成中，或者最后一条消息是 assistant 时显示
  const lastMessage = messages[messages.length - 1];
  const shouldShow = lastMessage?.role === 'assistant';

  const activeFiles = useMemo(
    () => (shouldShow && lastMessage?.progressSteps ? collectActiveFiles(lastMessage.progressSteps, workspaceDir) : []),
    [lastMessage, shouldShow, workspaceDir],
  );

  // 智能截断：最多显示 5 个，超过则显示 "+N 更多"
  const MAX_VISIBLE = 5;
  const visibleFiles = activeFiles.slice(0, MAX_VISIBLE);
  const hiddenCount = activeFiles.length - MAX_VISIBLE;

  const handleChipClick = async (file: ActiveFile) => {
    // 如果存在 diff，则直接展示 Diff 视图（不依赖 workspaceDir：路径已在 FILE_DIFF/progressSteps 中）
    if (file.diff) {
      const diffArtifactId = `mem-diff-${file.path}`;
      const diffArtifact: Artifact = {
        id: diffArtifactId,
        filename: `${file.filename} (Diff)`,
        type: 'code',
        content_type: 'text/plain',
        size: file.diff.length,
        preview_url: '',
        download_url: '',
        language: 'diff',
      };
      setCachedContent(diffArtifactId, file.diff);
      openArtifact(diffArtifact, file.diff_truncated ? { diffPreviewTruncated: true } : undefined);
      return;
    }

    if (!workspaceDir && !chatId) {
      return;
    }

    const artifactId = `mem-${file.path}`;
    const artifact: Artifact = {
      id: artifactId,
      filename: file.filename,
      type: 'code',
      content_type: 'text/plain',
      size: file.sizeBytes || 0,
      preview_url: '',
      download_url: '',
      language: file.extension,
    };

    await openWorkspaceFileInPortal({
      artifact,
      browsePath: file.path,
      chatId,
      workspaceDir: workspaceDir ?? undefined,
      portalOpenOptions: { lineRange: file.lineRange },
      formatTruncated: (content) => `/* [Warning] ${t('fileTooLarge')} */\n\n${content}`,
      formatNotFound: () => `// 👻 ${t('ghostFile')}`,
      onMissingContext: () => undefined,
    });
  };

  if (!shouldShow || activeFiles.length === 0) {
    return null;
  }

  return (
    <div className="flex flex-col w-full mb-2 animate-in fade-in slide-in-from-bottom-2 duration-300">
      <div className="flex items-center gap-2 px-1 mb-1.5">
        {/* 呼吸灯圆点 */}
        <span className="relative flex h-2 w-2">
          {isGenerating && (
            <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-indigo-400 opacity-75" />
          )}
          <span
            className={`relative inline-flex rounded-full h-2 w-2 ${isGenerating ? 'bg-indigo-500' : 'bg-slate-400 dark:bg-slate-600'}`}
          />
        </span>
        <span className="text-xs font-medium text-slate-500 dark:text-slate-400 uppercase tracking-wider">
          {t('title')}
        </span>
      </div>

      <div className="flex flex-wrap gap-2 overflow-x-auto pb-1 scrollbar-hide">
        <TooltipProvider delayDuration={200}>
          {visibleFiles.map((file, index) => (
            <Tooltip key={`${file.path}-${index}`}>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  onClick={() => handleChipClick(file)}
                  data-testid="active-file-chip"
                  data-filename={file.filename}
                  data-diff={file.diff ? '1' : '0'}
                  data-diff-truncated={file.diff_truncated ? '1' : '0'}
                  className="group flex items-center gap-2 px-2.5 py-1.5 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-lg hover:shadow-md hover:border-indigo-300 dark:hover:border-indigo-700 transition-all duration-200 cursor-pointer shrink-0"
                >
                  <FileIconSVG extension={file.extension} className="w-4 h-4" />
                  <span className="text-xs font-medium text-slate-700 dark:text-slate-300 truncate max-w-[150px]">
                    {file.filename}
                  </span>
                  {/* 操作状态指示器 */}
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${
                      file.action === 'write'
                        ? 'bg-orange-400'
                        : file.action === 'search'
                          ? 'bg-purple-400'
                          : 'bg-emerald-400'
                    }`}
                  />
                </button>
              </TooltipTrigger>
              <TooltipContent
                side="top"
                className="max-w-[300px] break-all bg-slate-900 text-slate-50 border-slate-800"
              >
                <div className="flex flex-col gap-1">
                  <span className="text-xs font-mono text-slate-300">
                    {file.relativePath}
                    {file.lineRange && <span className="text-indigo-400 ml-1">(Lines: {file.lineRange})</span>}
                  </span>
                  <span className="text-xs font-medium text-indigo-300">
                    {file.action === 'write'
                      ? t('action.modifying')
                      : file.action === 'search'
                        ? t('action.scanning')
                        : t('action.reading')}
                  </span>
                  <span className="text-[10px] text-slate-400 mt-1">
                    {file.sizeBytes !== undefined ? `${formatBytes(file.sizeBytes)} • ` : ''}
                    {t('previewHint')}
                  </span>
                </div>
              </TooltipContent>
            </Tooltip>
          ))}

          {hiddenCount > 0 && (
            <Tooltip>
              <TooltipTrigger asChild>
                <div className="flex items-center gap-1 px-2.5 py-1.5 bg-slate-50 dark:bg-slate-800/50 border border-slate-200 dark:border-slate-800 rounded-lg text-xs font-medium text-slate-500 dark:text-slate-400 cursor-default shrink-0">
                  +{hiddenCount} {t('more')}
                </div>
              </TooltipTrigger>
              <TooltipContent side="top" className="max-w-[300px] bg-slate-900 text-slate-50 border-slate-800">
                <div className="flex flex-col gap-1 max-h-[200px] overflow-y-auto scrollbar-hide">
                  {activeFiles.slice(MAX_VISIBLE).map((file, idx) => (
                    <div
                      key={idx}
                      className="flex items-center gap-2 text-xs py-1 border-b border-slate-800 last:border-0"
                    >
                      <span
                        className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                          file.action === 'write'
                            ? 'bg-orange-400'
                            : file.action === 'search'
                              ? 'bg-purple-400'
                              : 'bg-emerald-400'
                        }`}
                      />
                      <span className="font-mono text-slate-300 truncate">{file.relativePath}</span>
                    </div>
                  ))}
                </div>
              </TooltipContent>
            </Tooltip>
          )}
        </TooltipProvider>
      </div>
    </div>
  );
}
