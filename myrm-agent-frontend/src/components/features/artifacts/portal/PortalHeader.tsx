'use client';

import { X as Cancel01Icon, Download as Download01Icon, Copy as Copy01Icon, Check as Tick01Icon, ExternalLink as LinkSquare01Icon, Code as CodeIcon, Eye as ViewIcon, Maximize2 as Maximize01Icon, Minimize2 as Minimize01Icon, MousePointer2 as Cursor02Icon, MessageSquarePlus as CommentAdd02Icon, Quote as LeftToRightBlockQuoteIcon, CornerDownRight as SquareArrowMoveRightDownIcon, GitCompare as GitCompareIcon, PenLine as PencilEdit01Icon } from 'lucide-react';
import React from 'react';
import { cn } from '@/lib/utils/classnameUtils';

import type { PortalLayoutMode } from '@/store/useArtifactPortalStore';
import { Button } from '@/components/primitives/button';
import { Artifact, ArtifactType, ArtifactVersion } from '@/store/chat/types';
import { ArtifactDisplayMode } from '@/store/useArtifactPortalStore';
import { getArtifactIcon, formatBytes } from '../artifactUtils';
import VersionHistory from './VersionHistory';

interface PortalHeaderProps {
  artifact: Artifact;
  displayMode: ArtifactDisplayMode;
  isGenerating: boolean;
  isMobile: boolean;
  isFullscreen: boolean;
  copied: boolean;
  canPreviewContent: boolean;
  isHtml: boolean;
  isImage: boolean;
  /** 版本列表 */
  versions: ArtifactVersion[];
  /** 当前查看的版本索引（-1 表示最新） */
  viewingVersionIndex: number;
  /** Element picker mode active */
  pickerMode?: boolean;
  /** 当前布局模式 */
  portalMode?: PortalLayoutMode;
  onSetDisplayMode: (mode: ArtifactDisplayMode) => void;
  /** 切换布局模式 */
  onTogglePortalMode?: () => void;
  onCopy: () => void;
  onDownload: () => void;
  onOpenInNewTab: () => void;
  onToggleFullscreen: () => void;
  onClose: () => void;
  /** Toggle element picker */
  onTogglePicker?: () => void;
  /** Toggle review annotation panel */
  onToggleAnnotations?: () => void;
  /** Review annotation panel visible */
  showAnnotations?: boolean;
  /** 切换版本 */
  onSwitchVersion: (index: number) => void;
  /** 回滚版本 */
  onRollbackVersion: (index: number) => void;
  /** 是否为可编辑的电子表格类型 */
  isEditableSpreadsheet?: boolean;
  labels: {
    preview: string;
    code: string;
    diff?: string;
    edit?: string;
    copied: string;
    copyCode: string;
    openInNewTab: string;
    download: string;
    close: string;
    generating: string;
    type: (type: string) => string;
    elementPicker?: string;
    annotations?: string;
    sideBySide?: string;
    overlay?: string;
  };
}

/** Portal 头部工具栏 */
const PortalHeader: React.FC<PortalHeaderProps> = ({
  artifact,
  displayMode,
  isGenerating,
  isMobile,
  isFullscreen,
  copied,
  canPreviewContent,
  isHtml,
  isImage,
  isEditableSpreadsheet,
  pickerMode,
  portalMode,
  versions,
  viewingVersionIndex,
  onSetDisplayMode,
  onTogglePortalMode,
  onCopy,
  onDownload,
  onOpenInNewTab,
  onToggleFullscreen,
  onClose,
  onTogglePicker,
  onToggleAnnotations,
  showAnnotations,
  onSwitchVersion,
  onRollbackVersion,
  labels,
}) => {
  const Icon = getArtifactIcon(artifact.type as ArtifactType, artifact.filename);

  return (
    <div
      className={cn(
        'flex-shrink-0 border-b border-border',
        isMobile ? 'flex flex-col gap-3 px-4 py-3' : 'flex items-center justify-between px-4 py-3',
      )}
    >
      {/* 文件信息 */}
      <div className="flex items-center gap-3 min-w-0">
        <div className="w-8 h-8 rounded-lg bg-muted flex items-center justify-center flex-shrink-0">
          <Icon className="w-4 h-4 text-muted-foreground" />
        </div>
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-medium text-foreground truncate">{artifact.filename}</h3>
          <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <span>{labels.type(artifact.type)}</span>
            <span>·</span>
            <span>{formatBytes(artifact.size)}</span>
            {isGenerating && (
              <>
                <span>·</span>
                <span className="inline-flex items-center gap-1 text-primary">
                  <span className="relative flex h-2 w-2">
                    <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-primary opacity-75" />
                    <span className="relative inline-flex rounded-full h-2 w-2 bg-primary" />
                  </span>
                  {labels.generating}
                </span>
              </>
            )}
          </div>
        </div>
        {isMobile && (
          <Button variant="ghost" size="icon" className="w-8 h-8 flex-shrink-0" onClick={onClose} title={labels.close}>
            <Cancel01Icon className="w-4 h-4" />
          </Button>
        )}
      </div>

      {/* 工具栏 */}
      <div
        className={cn('flex items-center', isMobile ? 'gap-2 overflow-x-auto pb-1 -mx-4 px-4 scrollbar-hide' : 'gap-1')}
      >
        {/* 模式切换 */}
        {canPreviewContent && (
          <div className={cn('flex items-center bg-muted rounded-lg p-0.5 flex-shrink-0', !isMobile && 'mr-2')}>
            <button
              onClick={() => onSetDisplayMode(ArtifactDisplayMode.Preview)}
              className={cn(
                'flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium transition-colors whitespace-nowrap',
                displayMode === ArtifactDisplayMode.Preview
                  ? 'bg-background text-foreground'
                  : 'text-muted-foreground hover:text-foreground',
              )}
            >
              <ViewIcon className="w-3.5 h-3.5" />
              {labels.preview}
            </button>
            <button
              onClick={() => onSetDisplayMode(ArtifactDisplayMode.Code)}
              className={cn(
                'flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium transition-colors whitespace-nowrap',
                displayMode === ArtifactDisplayMode.Code
                  ? 'bg-background text-foreground'
                  : 'text-muted-foreground hover:text-foreground',
              )}
            >
              <CodeIcon className="w-3.5 h-3.5" />
              {labels.code}
            </button>
            {versions.length >= 2 && (
              <button
                onClick={() => onSetDisplayMode(ArtifactDisplayMode.Diff)}
                className={cn(
                  'flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium transition-colors whitespace-nowrap',
                  displayMode === ArtifactDisplayMode.Diff
                    ? 'bg-background text-foreground'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                <GitCompareIcon className="w-3.5 h-3.5" />
                {labels.diff ?? 'Diff'}
              </button>
            )}
            {isEditableSpreadsheet && (
              <button
                onClick={() => onSetDisplayMode(ArtifactDisplayMode.Edit)}
                className={cn(
                  'flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium transition-colors whitespace-nowrap',
                  displayMode === ArtifactDisplayMode.Edit
                    ? 'bg-background text-foreground'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                <PencilEdit01Icon className="w-3.5 h-3.5" />
                {labels.edit ?? 'Edit'}
              </button>
            )}
          </div>
        )}

        {/* Element picker toggle */}
        {isHtml && displayMode === ArtifactDisplayMode.Preview && onTogglePicker && !isMobile && (
          <Button
            variant="ghost"
            size="icon"
            className={cn('w-8 h-8 flex-shrink-0', pickerMode && 'bg-primary/10 text-primary')}
            onClick={onTogglePicker}
            title={labels.elementPicker}
          >
            <Cursor02Icon className="w-4 h-4" />
          </Button>
        )}

        {/* Review annotation panel toggle */}
        {onToggleAnnotations && (
          <Button
            variant="ghost"
            size="icon"
            className={cn('w-8 h-8 flex-shrink-0', showAnnotations && 'bg-primary/10 text-primary')}
            onClick={onToggleAnnotations}
            title={labels.annotations}
            data-testid="annotation-toggle"
          >
            <CommentAdd02Icon className="w-4 h-4" />
          </Button>
        )}

        {/* 复制按钮 */}
        {canPreviewContent && (
          <Button
            variant="ghost"
            size="icon"
            className="w-8 h-8 flex-shrink-0"
            onClick={onCopy}
            title={copied ? labels.copied : labels.copyCode}
          >
            {copied ? <Tick01Icon className="w-4 h-4 text-green-500" /> : <Copy01Icon className="w-4 h-4" />}
          </Button>
        )}

        {/* 新标签页打开 */}
        {(isHtml || isImage) && (
          <Button
            variant="ghost"
            size="icon"
            className="w-8 h-8 flex-shrink-0"
            onClick={onOpenInNewTab}
            title={labels.openInNewTab}
          >
            <LinkSquare01Icon className="w-4 h-4" />
          </Button>
        )}

        {/* 版本历史 */}
        {versions.length > 0 && (
          <VersionHistory
            versions={versions}
            viewingIndex={viewingVersionIndex}
            isGenerating={isGenerating}
            onSwitchVersion={onSwitchVersion}
            onRollback={onRollbackVersion}
          />
        )}

        {/* 下载按钮 */}
        <Button
          variant="ghost"
          size="icon"
          className="w-8 h-8 flex-shrink-0"
          onClick={onDownload}
          title={labels.download}
        >
          <Download01Icon className="w-4 h-4" />
        </Button>

        {/* 布局模式切换 */}
        {!isMobile && !isFullscreen && onTogglePortalMode && (
          <Button
            variant="ghost"
            size="icon"
            className="w-8 h-8 flex-shrink-0"
            onClick={onTogglePortalMode}
            title={portalMode === 'side-by-side' ? labels.overlay : labels.sideBySide}
          >
            {portalMode === 'side-by-side' ? (
              <SquareArrowMoveRightDownIcon className="w-4 h-4" />
            ) : (
              <LeftToRightBlockQuoteIcon className="w-4 h-4" />
            )}
          </Button>
        )}

        {/* 全屏切换 */}
        {!isMobile && (
          <Button variant="ghost" size="icon" className="w-8 h-8 flex-shrink-0" onClick={onToggleFullscreen}>
            {isFullscreen ? <Minimize01Icon className="w-4 h-4" /> : <Maximize01Icon className="w-4 h-4" />}
          </Button>
        )}

        {/* 关闭按钮 */}
        {!isMobile && (
          <Button variant="ghost" size="icon" className="w-8 h-8 flex-shrink-0" onClick={onClose} title={labels.close}>
            <Cancel01Icon className="w-4 h-4" />
          </Button>
        )}
      </div>
    </div>
  );
};

export default PortalHeader;
